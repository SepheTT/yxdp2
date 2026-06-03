"""Platform reasoning node — drives LLM using reasoning_units from the workbench.

Each reasoning_unit is executed independently with its own context slice:
  1. Select relevant document sections (from section_files, not scan_summary)
  2. Select relevant facts (by fact_path)
  3. Pre-retrieve KB evidence (by evidence_intents) — TODO: wire to KB search
  4. Assemble prompt: system_template + task_template + policy_notes + data + checkpoints
  5. Call LLM
  6. Validate output against completion_policy
  7. Parse structured output into findings

The node produces `state["findings"]` in the same format as `run_skill_reasoning`,
so downstream nodes (retrieve_evidence, bind_evidence, etc.) work unchanged.

For summary/education units, output is stored in `state["platform_document_outputs"]`
instead of being wrapped as fake findings.
"""
from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from app.graph.cancellation import ReviewRunCancelled
from app.graph.nodes.checkpoint_evidence_selector import select_checkpoint_evidence_snippets
from app.graph.nodes.chart_qc_json_parser import parse_chart_qc_json_output
from app.graph.nodes._unit_lineage import record_unit_lineage
from app.graph.progress import ProgressEvent
from app.graph.state import GraphState
from app.llm.model_router import resolve_task_model
from app.services.clinical_method_bundle_service import (
    HYBRID_DETERMINISTIC_HINT_POLICY,
    resolve_deterministic_hint_policy,
)
from app.services.chart_qc_0519_deterministic import resolve_chart_qc_0519_checkpoint

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("audit.deterministic_hint_policy")

_MAX_SECTION_CHARS_PER_UNIT = 6000
_MAX_FACTS_CHARS = 2000
_REASONING_MAX_PARALLEL_DEFAULT = 1
_REASONING_MAX_PARALLEL_CAP = 4
_CHART_QC_PARSE_RETRY_ERROR_CODES = frozenset({
    "json_parse_failed",
    "json_parse_truncated",
    "unsupported_batched_response",
})
_HINT_CONFIDENCE_ORDER = {"low": 1, "medium": 2, "high": 3}
_HYBRID_FAIL_MIN_CONFIDENCE = str(HYBRID_DETERMINISTIC_HINT_POLICY["fail_confidence_min"])
_HYBRID_PASS_MIN_CONFIDENCE = str(HYBRID_DETERMINISTIC_HINT_POLICY["pass_confidence_min"])
_FORMAL_QC_REVIEW_FAIL_MIN_CONFIDENCE = "medium"
_FORMAL_QC_REVIEW_FAIL_REASONS = frozenset({
    "empty_value",
    "placeholder_value",
    "invalid_placeholder",
    "missing_time_component",
    "all_care_days_empty",
    "rescue_counts_empty",
    "success_count_exceeds_total",
})
_FORMAL_QC_UNSAFE_PASS_REASONS = frozenset({
    "value_present",
})
_FORMAL_RULE_LOOKUP_MISSING_CODE = "formal_rule_lookup_missing"
_FORMAL_QC_DIRECT_INSUFFICIENT_ACTIONS = frozenset({
    "insufficient_info",
    "direct_insufficient",
    "emit_insufficient",
    "skip_llm_insufficient",
})
_FORMAL_QC_LLM_REQUIRED_PATTERNS = (
    "记录时间-入院时间",
    "记录时间－入院时间",
    "完成时间距",
    "至少3天有一次病程记录",
    "每天至少一次病程记录",
    "至少2天一次病程",
    "相似度",
    "复制粘贴",
    "雷同",
    "前后重要信息矛盾",
    "前后矛盾",
    "不一致",
    "一致",
    "手术级别高",
    "签字",
    "签名",
    "入院时间",
    "出院时间",
    "主要诊断",
    "住院天数",
    "替代方案",
    "替代医疗方案",
    "操作过程",
    "相应的报告单",
)
_LLM_FAILURE_ERROR_CODES = frozenset({
    "llm_call_failed",
    "llm_provider_insufficient_balance",
    "llm_provider_invalid_response",
    "llm_provider_missing_choices",
    "llm_output_parse_failed",
    "llm_call_timeout",
    "json_parse_failed",
    "json_parse_truncated",
    "unsupported_batched_response",
})


def _is_chart_qc_reasoning_context(state: dict[str, Any] | None, review_type: str) -> bool:
    if review_type == "chart_qc_case_review":
        return True
    if isinstance(state, dict) and str(state.get("current_capability_type") or "").strip() == "chart_qc":
        return True
    return False


def _resolve_reasoning_max_parallel(
    reasoning_schema: dict[str, Any] | None,
    state: dict[str, Any] | None,
    review_type: str,
) -> int:
    """Resolve chart-QC-only reasoning unit concurrency.

    Accel-1 must stay opt-in and isolated. Existing skills, and chart-QC
    schemas without an explicit max_parallel, remain serial.
    """
    if not _is_chart_qc_reasoning_context(state, review_type):
        return _REASONING_MAX_PARALLEL_DEFAULT
    if not isinstance(reasoning_schema, dict):
        return _REASONING_MAX_PARALLEL_DEFAULT

    raw = reasoning_schema.get("max_parallel")
    if raw is None:
        return _REASONING_MAX_PARALLEL_DEFAULT
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return _REASONING_MAX_PARALLEL_DEFAULT
    if value < 1:
        return _REASONING_MAX_PARALLEL_DEFAULT
    return min(value, _REASONING_MAX_PARALLEL_CAP)


def _should_retry_chart_qc_parse_failure(
    parsed: dict[str, Any],
    *,
    review_type: str,
    state: dict[str, Any] | None,
) -> bool:
    if not _is_chart_qc_reasoning_context(state, review_type):
        return False
    if parsed.get("parsed_ok", True):
        return False
    return str(parsed.get("error_code") or "").strip() in _CHART_QC_PARSE_RETRY_ERROR_CODES


def _append_chart_qc_json_retry_contract(prompt: str, *, error_code: str = "") -> str:
    reason = f"上一次输出错误码：{error_code}。" if error_code else "上一次输出不是合法 JSON。"
    return (
        f"{prompt}\n\n"
        "## JSON 输出重试硬约束\n"
        f"{reason}\n"
        "本次必须只输出一个可被 json.loads 解析的 JSON 对象，不得输出 Markdown、代码块、解释文字或第二个 JSON 对象。\n"
        '顶层格式必须是 {"results":[...]}。\n'
        "results 必须覆盖本批次检查点列表中的每一个 id，且不得新增其他 id。\n"
        '每个 result 只能使用这些键："id", "result", "reasoning", "recommendation", "severity", "kb_query_hints"。\n'
        'result 只能是 "issue", "pass", "insufficient", "na" 之一。\n'
        "所有字符串必须使用 JSON 双引号；字符串内部如需引用病历原文，只保留最短必要短句，并正确转义引号和换行。\n"
        "如果证据不足，返回 insufficient，不要用长篇说明替代合法 JSON。"
    )


def _emit_reasoning_progress(
    state: dict[str, Any] | None,
    *,
    status: str,
    label: str,
    detail: str = "",
    elapsed_s: float = 0.0,
    node: str = "run_reasoning_units",
    unit_idx: int = 0,
    total_units: int = 1,
) -> None:
    if not isinstance(state, dict):
        return
    callback = state.get("_progress_callback")
    if not callable(callback):
        return
    try:
        callback(
            ProgressEvent(
                node=node,
                status=status,
                label=label,
                detail=detail,
                elapsed_s=elapsed_s,
                step_index=max(0, unit_idx),
                total_steps=max(1, total_units),
                phase=3,
            )
        )
    except Exception:
        logger.exception("run_reasoning_units progress callback failed status=%s label=%s", status, label)


def _unit_progress_label(unit_idx: int, total_units: int, unit_name: str) -> str:
    return f"质控单元 {unit_idx + 1}/{max(1, total_units)}：{unit_name}"


def _raise_if_cancel_requested(state: dict[str, Any] | None) -> None:
    if not isinstance(state, dict):
        return
    cancel_check = state.get("_cancel_check")
    if callable(cancel_check):
        cancel_check()


class ReasoningUnitLLMTimeout(RuntimeError):
    code = "llm_call_timeout"


def _is_timeout_exception(exc: Exception) -> bool:
    try:
        import httpx
        if isinstance(exc, httpx.TimeoutException):
            return True
    except Exception:
        pass
    return isinstance(exc, TimeoutError) or "timeout" in str(exc).lower()


def _is_chart_qc_audit_context(source_context: dict[str, Any] | None) -> bool:
    source_context = source_context or {}
    markers = (
        source_context.get("capability_type"),
        source_context.get("current_capability_type"),
        source_context.get("review_type"),
        source_context.get("facts_contract_id"),
    )
    return any("chart_qc" in str(value or "").lower() for value in markers)


def _record_runtime_diagnostic(
    state: dict[str, Any] | None,
    *,
    code: str,
    message: str,
    unit_name: str = "",
    unit_idx: int | None = None,
    review_type: str = "",
    severity: str = "warning",
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    diagnostic = {
        "node": "run_reasoning_units",
        "code": code,
        "severity": severity,
        "message": message,
        "unit_name": unit_name,
    }
    if unit_idx is not None:
        diagnostic["unit_idx"] = unit_idx
    if review_type:
        diagnostic["review_type"] = review_type
    if detail:
        diagnostic["detail"] = detail

    if state is not None:
        state.setdefault("runtime_diagnostics", []).append(diagnostic)
        state.setdefault("warnings", []).append({
            "node": "run_reasoning_units",
            "code": code,
            "message": message,
            "severity": severity,
            "unit_name": unit_name,
        })
        if code in _LLM_FAILURE_ERROR_CODES:
            state.setdefault("flags", {})["llm_runtime_degraded"] = True
    return diagnostic

# ---------------------------------------------------------------------------
# Phase A0: Unified checkpoint outcome schema + builder
# ---------------------------------------------------------------------------

_RAW_TO_STATUS = {
    "pass": "pass",
    "na": "na",
    "fail": "issue",
    "needs_plan": "needs_plan",
    "insufficient_info": "insufficient",
}

_OUTCOME_STATUS_VALUES = frozenset(
    ("pass", "na", "issue", "needs_plan", "insufficient", "skipped", "error")
)

_OUTCOME_CHECKPOINT_METADATA_KEYS = (
    "rule_id",
    "rule_code",
    "rule_name",
    "rule_title",
    "source_name",
    "rule_requirement",
    "rule_group_code",
    "rule_group_name",
    "qc_category",
    "qc_lane",
    "deduct_points",
    "scoring_source",
    "single_reject",
    "trigger_condition",
    "evidence_required",
    "evidence_fields",
    "applicable_when",
    "not_applicable_when",
    "requires_system_data",
    "source_row_id",
    "source_workbook",
    "rule_ref",
    "reference",
    "formal_rule_id",
)


def _outcome_checkpoint_metadata(checkpoint: dict[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    for key in _OUTCOME_CHECKPOINT_METADATA_KEYS:
        value = checkpoint.get(key)
        if value is None or value == "":
            continue
        metadata[key] = value
    checkpoint_id = str(checkpoint.get("id") or checkpoint.get("checkpoint_id") or "").strip()
    if checkpoint_id:
        metadata.setdefault("rule_code", checkpoint_id)
    checkpoint_text = str(checkpoint.get("check") or "").strip()
    if checkpoint_text:
        metadata.setdefault("rule_name", checkpoint_text[:200])
    severity = str(checkpoint.get("severity") or "").strip()
    if severity:
        metadata.setdefault("severity", severity)
    return metadata


def emit_outcome(
    *,
    unit: dict,
    checkpoint: dict,
    raw_result: str,
    status: str,
    source: str,
    confidence: float | None = None,
    rationale: str = "",
    recommendation: str = "",
    kb_query_hints: list[str] | None = None,
    selected_section_ids: list[str] | None = None,
    selected_fact_paths: list[str] | None = None,
    missing_required_inputs: list[str] | None = None,
    batch_id: str | None = None,
    llm_event_id: str | None = None,
) -> dict[str, Any]:
    """Build a single checkpoint outcome dict with unified schema.

    Every code path that produces a checkpoint result (LLM, completion_policy,
    precondition, parser error, timeout) must call this function so that the
    schema is guaranteed consistent.
    """
    # clinician_visible: error/timeout/exception outcomes don't project into findings
    clinician_visible = source not in ("parser", "timeout", "exception") and status != "error"
    checkpoint_metadata = _outcome_checkpoint_metadata(checkpoint)

    outcome = {
        "unit_id": str(unit.get("unit_id", "")),
        "unit_name": str(unit.get("unit_name", "")),
        "checkpoint_id": str(checkpoint.get("id", checkpoint.get("checkpoint_id", ""))),
        "checkpoint_text": str(checkpoint.get("check", ""))[:200],
        "raw_result": str(raw_result),
        "status": str(status) if status in _OUTCOME_STATUS_VALUES else "error",
        "source": str(source),
        "checkpoint_severity": str(checkpoint.get("severity", "")),
        "confidence": confidence,
        "clinician_visible": clinician_visible,
        "rationale": str(rationale)[:500],
        "recommendation": str(recommendation)[:300],
        "kb_query_hints": (kb_query_hints or [])[:5],
        "selected_section_ids": (selected_section_ids or [])[:20],
        "selected_fact_paths": (selected_fact_paths or [])[:30],
        "missing_required_inputs": (missing_required_inputs or [])[:20],
        "batch_id": batch_id,
        "llm_event_id": llm_event_id,
    }
    if checkpoint_metadata:
        outcome["checkpoint_metadata"] = checkpoint_metadata
        for key in _OUTCOME_CHECKPOINT_METADATA_KEYS:
            if key in checkpoint_metadata:
                outcome[key] = checkpoint_metadata[key]
    return outcome


# ---------------------------------------------------------------------------
# Phase C: Conservative precondition check
# ---------------------------------------------------------------------------

_VALID_FACT_ROOTS = {"patient_facts", "clinical_facts"}


def _resolve_fact_path(path: str, patient_facts: dict, clinical_facts: dict) -> tuple[Any, str | None]:
    """Resolve a dotted fact path like 'clinical_facts.clinical_typing.gi_bleeding_event'.

    Returns (value, error).  error is None on success, or a diagnostic string
    when the root is unrecognised (configuration bug, not extractor miss).
    """
    segments = path.split(".")
    root = segments[0]
    if root not in _VALID_FACT_ROOTS:
        return None, f"unsupported fact root '{root}' (expected one of {_VALID_FACT_ROOTS})"
    source = patient_facts if root == "patient_facts" else clinical_facts
    value: Any = source
    for seg in segments[1:]:
        if isinstance(value, dict):
            value = value.get(seg)
        else:
            return None, None
    return value, None


def _check_precondition(
    pc: dict, patient_facts: dict, clinical_facts: dict,
) -> tuple[bool, str]:
    """Check a single precondition against extracted facts.

    Returns (met, confidence_level).
    confidence_level is 'high' when the fact path resolves to a definitive
    value, 'low' when the path is missing or the value is ambiguous (e.g.
    'unknown'), indicating the extractor may have missed it.
    """
    path = pc.get("path", "")
    value, resolve_error = _resolve_fact_path(path, patient_facts, clinical_facts)

    if resolve_error is not None:
        # Configuration bug — treat as met so the LLM still runs, and log a warning
        logger.warning("Precondition config error for path '%s': %s — skipping precondition", path, resolve_error)
        return True, "high"

    # Path not found or None → low confidence (extractor might have missed it)
    if value is None:
        return False, "low"

    pc_type = pc.get("type", "fact_flag")

    if pc_type == "fact_flag":
        op = pc.get("operator", "contains")

        if op == "contains":
            target = pc.get("value", "")
            if isinstance(value, list):
                met = target in value
            elif isinstance(value, str):
                met = target in value
            else:
                met = str(target) == str(value)

        elif op == "equals":
            met = str(value) == str(pc.get("value", ""))

        elif op == "not_equals":
            met = str(value) != str(pc.get("value", ""))

        elif op == "truthy":
            met = bool(value) and str(value).lower() not in ("unknown", "false", "no", "0", "none", "")

        else:
            # Unknown operator → conservative, treat as met
            return True, "high"

        # Value exists but is "unknown" → low confidence even if check fails
        if not met and str(value).lower() == "unknown":
            return False, "low"

        return met, "high" if not met else "high"

    # Unknown precondition type → conservative, treat as met
    return True, "high"


def _check_preconditions(
    unit: dict, patient_facts: dict, clinical_facts: dict,
) -> tuple[list[dict], bool]:
    """Check all preconditions for a unit.

    Returns (outcomes, short_circuit).
    If short_circuit is True, the caller should skip LLM and return outcomes.
    """
    preconditions = unit.get("preconditions") or []
    if not preconditions:
        return [], False

    checkpoints = unit.get("checkpoints") or []

    for pc in preconditions:
        met, confidence_level = _check_precondition(pc, patient_facts, clinical_facts)
        if not met:
            skip_status = pc.get(f"on_{confidence_level}_confidence_fail", "skipped")
            raw = "not_applicable" if skip_status == "na" else "signal_absent"
            reason_code = pc.get("reason_code", "precondition_not_met")

            outcomes = [
                emit_outcome(
                    unit=unit,
                    checkpoint=cp,
                    raw_result=raw,
                    status=skip_status,
                    source="precondition",
                    rationale=f"Precondition '{pc.get('path')}' not met "
                              f"({confidence_level} confidence): {reason_code}",
                )
                for cp in checkpoints
            ]
            logger.info(
                "  Precondition short-circuit: %s → %s (%s confidence, %s)",
                pc.get("path"), skip_status, confidence_level, reason_code,
            )
            return outcomes, True

    return [], False


def map_raw_result_to_status(raw_result: str) -> str:
    """Map LLM raw_result to platform status enum."""
    return _RAW_TO_STATUS.get(raw_result, "insufficient")


def build_outcome_summary(outcomes: list[dict]) -> dict[str, Any]:
    """Aggregate checkpoint outcomes into a summary dict."""
    counter: dict[str, int] = {}
    for o in outcomes:
        s = str(o.get("status", "unknown"))
        counter[s] = counter.get(s, 0) + 1
    unit_ids = set(str(o.get("unit_id", "")) for o in outcomes)
    return {
        "total_units": len(unit_ids),
        "total_checkpoints": len(outcomes),
        **{k: counter.get(k, 0) for k in
           ("pass", "na", "issue", "needs_plan", "insufficient", "skipped", "error")},
    }


def _hint_confidence_at_least(value: str, minimum: str) -> bool:
    return _HINT_CONFIDENCE_ORDER.get(str(value or "").strip().lower(), 0) >= _HINT_CONFIDENCE_ORDER.get(minimum, 0)


def _selected_section_indexes(section_ids: list[str]) -> set[int]:
    indexes: set[int] = set()
    for section_id in section_ids or []:
        try:
            indexes.add(int(str(section_id).rsplit("#", 1)[1]))
        except (IndexError, TypeError, ValueError):
            continue
    return indexes


def _supports_deterministic_hybrid(checkpoint: dict[str, Any]) -> bool:
    if _explicit_formal_qc_engine(checkpoint) is not None:
        return True
    return str(checkpoint.get("source") or "").strip() == "shandong_checklist"


def _explicit_formal_qc_engine(checkpoint: dict[str, Any]) -> str | None:
    formal_qc = checkpoint.get("deterministic_formal_qc")
    if isinstance(formal_qc, dict) and formal_qc.get("enabled") is True:
        engine = str(formal_qc.get("engine") or formal_qc.get("execution_engine") or "").strip()
        if engine in {"", "document_field_hints_v1"}:
            return engine or "document_field_hints_v1"
    return None


def _formal_qc_review_hint_as_fail(hint: dict[str, Any]) -> dict[str, Any] | None:
    if str(hint.get("suggested_result") or "").strip() != "review":
        return None
    reason = str(hint.get("reason") or "").strip()
    if reason not in _FORMAL_QC_REVIEW_FAIL_REASONS:
        return None
    if not _hint_confidence_at_least(
        str(hint.get("confidence") or ""),
        _FORMAL_QC_REVIEW_FAIL_MIN_CONFIDENCE,
    ):
        return None
    evidence = str(hint.get("evidence") or "").strip()
    if not evidence:
        return None
    chosen = dict(hint)
    chosen["suggested_result"] = "fail"
    chosen["_formal_qc_original_suggested_result"] = "review"
    chosen["_formal_qc_compiled_reason"] = reason
    return chosen


def _formal_qc_hint_allows_pass(hint: dict[str, Any]) -> bool:
    reason = str(hint.get("reason") or "").strip()
    return reason not in _FORMAL_QC_UNSAFE_PASS_REASONS


def _formal_rule_id_for_checkpoint(checkpoint: dict[str, Any]) -> str:
    return str(checkpoint.get("formal_rule_id") or "").strip()


def _requires_formal_rule_lookup(checkpoint: dict[str, Any]) -> bool:
    source = str(checkpoint.get("source") or "").strip()
    return bool(
        _formal_rule_id_for_checkpoint(checkpoint)
        or str(checkpoint.get("formal_rules_ref") or "").strip()
        or source == "formal_rules"
    )


def _mark_formal_rule_lookup_missing(
    checkpoint: dict[str, Any],
    *,
    reason: str,
) -> dict[str, Any]:
    marked = dict(checkpoint)
    marked["_formal_rule_lookup_missing"] = True
    marked["_formal_rule_lookup_missing_reason"] = reason
    return marked


def _formal_rule_for_checkpoint(
    checkpoint: dict[str, Any],
    formal_rules_by_checkpoint: dict[str, dict[str, Any]] | None,
) -> dict[str, Any] | None:
    if not isinstance(formal_rules_by_checkpoint, dict):
        return None
    candidates = [
        _formal_rule_id_for_checkpoint(checkpoint),
        str(checkpoint.get("id") or checkpoint.get("checkpoint_id") or "").strip(),
    ]
    for key in candidates:
        if not key:
            continue
        rule = formal_rules_by_checkpoint.get(key)
        if isinstance(rule, dict):
            return rule
    return None


def _checkpoint_from_formal_rule(rule: dict[str, Any]) -> dict[str, Any]:
    checkpoint = rule.get("checkpoint")
    if isinstance(checkpoint, dict):
        expanded = dict(checkpoint)
    else:
        expanded = {}
    checkpoint_id = str(rule.get("checkpoint_id") or expanded.get("id") or "").strip()
    if checkpoint_id:
        expanded["id"] = checkpoint_id
    expanded.setdefault("check", str(rule.get("check") or ""))
    expanded.setdefault("field", str(rule.get("field") or ""))
    expanded.setdefault("severity", str(rule.get("severity") or ""))
    expanded.setdefault("source", str(rule.get("source") or "formal_rules"))
    if str(rule.get("formal_rule_id") or "").strip():
        expanded["formal_rule_id"] = str(rule.get("formal_rule_id") or "").strip()
    formal_qc = expanded.get("deterministic_formal_qc")
    if not isinstance(formal_qc, dict):
        execution = rule.get("execution") if isinstance(rule.get("execution"), dict) else {}
        expanded["deterministic_formal_qc"] = {
            "enabled": True,
            "version": str(rule.get("marker_version") or "2026-05-16-v1"),
            "checker_type": "formal_qc",
            "engine": str(execution.get("engine") or "document_field_hints_v1"),
            "hint_source": str(execution.get("hint_source") or "document_field_hints"),
            "unresolved_action": str(execution.get("unresolved_action") or "fallback_to_llm"),
            "evidence_required": True,
            "clinical_meaning_inference_allowed": False,
        }
    return expanded


def _expand_formal_checkpoint(
    checkpoint: dict[str, Any],
    formal_rules_by_checkpoint: dict[str, dict[str, Any]] | None,
) -> dict[str, Any]:
    rule = _formal_rule_for_checkpoint(checkpoint, formal_rules_by_checkpoint)
    if rule is None:
        if _requires_formal_rule_lookup(checkpoint):
            return _mark_formal_rule_lookup_missing(
                checkpoint,
                reason="formal rule id/ref was present but no matching formal_rules entry was loaded",
            )
        return checkpoint
    expanded = _checkpoint_from_formal_rule(rule)
    if not expanded.get("id"):
        return _mark_formal_rule_lookup_missing(
            checkpoint,
            reason="matching formal_rules entry did not contain a usable checkpoint id",
        )
    return expanded


def _formal_rules_by_checkpoint(reasoning_schema: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not isinstance(reasoning_schema, dict):
        return {}
    formal_rules = reasoning_schema.get("formal_rules")
    rules = formal_rules.get("rules") if isinstance(formal_rules, dict) else None
    if not isinstance(rules, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        rule_id = str(rule.get("formal_rule_id") or rule.get("rule_id") or "").strip()
        checkpoint_id = str(rule.get("checkpoint_id") or "").strip()
        if rule_id:
            result[rule_id] = rule
        if checkpoint_id:
            result[checkpoint_id] = rule
    return result


def _formal_rule_lookup_missing_outcomes(
    *,
    unit: dict[str, Any],
    unit_name: str,
    unit_idx: int,
    review_type: str,
    checkpoints: list[dict[str, Any]],
    selected_section_ids: list[str],
    state: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    outcomes: list[dict[str, Any]] = []
    for checkpoint in checkpoints:
        cp_id = str(checkpoint.get("id") or checkpoint.get("checkpoint_id") or "").strip()
        formal_rule_id = _formal_rule_id_for_checkpoint(checkpoint)
        reason = str(checkpoint.get("_formal_rule_lookup_missing_reason") or "formal rule lookup failed")
        message = (
            "形式质控代码规则未能展开，已按信息不足处理："
            f"checkpoint={cp_id or 'unknown'}, formal_rule_id={formal_rule_id or 'unknown'}"
        )
        detail = {
            "checkpoint_id": cp_id,
            "formal_rule_id": formal_rule_id,
            "reason": reason,
        }
        _record_runtime_diagnostic(
            state,
            code=_FORMAL_RULE_LOOKUP_MISSING_CODE,
            message=message,
            unit_name=str(unit_name),
            unit_idx=unit_idx,
            review_type=review_type,
            severity="warning",
            detail=detail,
        )
        audit_logger.warning(
            "formal_rule_lookup_missing %s",
            {
                "unit_name": str(unit_name),
                "unit_idx": unit_idx,
                "review_type": review_type,
                **detail,
            },
        )
        outcomes.append(
            emit_outcome(
                unit=unit,
                checkpoint=checkpoint,
                raw_result=_FORMAL_RULE_LOOKUP_MISSING_CODE,
                status="insufficient",
                source="formal_rules",
                rationale=message,
                selected_section_ids=selected_section_ids,
                missing_required_inputs=[
                    f"formal_rule:{formal_rule_id or cp_id or 'unknown'}",
                ],
            )
        )
    return outcomes


def _pick_deterministic_hint_for_checkpoint(
    *,
    checkpoint: dict[str, Any],
    section_files: list[dict[str, Any]],
    selected_section_ids: list[str],
    fail_confidence_min: str = _HYBRID_FAIL_MIN_CONFIDENCE,
    pass_confidence_min: str = _HYBRID_PASS_MIN_CONFIDENCE,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    checkpoint_id = str(checkpoint.get("id") or "").strip()
    if not checkpoint_id:
        return None, []

    section_indexes = _selected_section_indexes(selected_section_ids)
    candidates: list[dict[str, Any]] = []
    for index, section in enumerate(section_files):
        if section_indexes and index not in section_indexes:
            continue
        for hint in section.get("field_hints") or []:
            if not isinstance(hint, dict):
                continue
            if str(hint.get("item_id") or "").strip() != checkpoint_id:
                continue
            candidate = dict(hint)
            candidate["_section_index"] = index
            candidate["_section_type"] = str(section.get("section_type") or "")
            candidate["_instance_name"] = str(section.get("instance_name") or "")
            candidates.append(candidate)

    if not candidates:
        return None, []

    formal_qc_engine = _explicit_formal_qc_engine(checkpoint)
    if formal_qc_engine is not None:
        for hint in candidates:
            formal_fail = _formal_qc_review_hint_as_fail(hint)
            if formal_fail is not None:
                formal_fail["_formal_qc_engine"] = formal_qc_engine
                return formal_fail, candidates

    high_fails = [
        hint
        for hint in candidates
        if str(hint.get("suggested_result") or "").strip() == "fail"
        and _hint_confidence_at_least(str(hint.get("confidence") or ""), fail_confidence_min)
    ]
    if high_fails:
        if formal_qc_engine is not None:
            high_fails[0]["_formal_qc_engine"] = formal_qc_engine
        return high_fails[0], candidates

    strong_passes = [
        hint
        for hint in candidates
        if str(hint.get("suggested_result") or "").strip() == "pass"
        and _hint_confidence_at_least(str(hint.get("confidence") or ""), pass_confidence_min)
        and (formal_qc_engine is None or _formal_qc_hint_allows_pass(hint))
    ]
    if strong_passes and len(strong_passes) == len(candidates):
        if formal_qc_engine is not None:
            strong_passes[0]["_formal_qc_engine"] = formal_qc_engine
        return strong_passes[0], candidates

    return None, candidates


def _hint_confidence_score(result: str, confidence: str, severity: str) -> float:
    base = _default_platform_confidence(result, severity)
    confidence_key = str(confidence or "").strip().lower()
    if confidence_key == "high":
        return min(0.95, base + 0.15)
    if confidence_key == "medium":
        return min(0.88, base + 0.05)
    return base


def _render_deterministic_hint_reasoning(
    *,
    checkpoint: dict[str, Any],
    hint: dict[str, Any],
    candidate_count: int,
) -> str:
    result = str(hint.get("suggested_result") or "").strip()
    label = "issue" if result == "fail" else "pass"
    formal_engine = str(hint.get("_formal_qc_engine") or "").strip()
    checker_label = "形式质控规则引擎" if formal_engine else "结构化字段提示"
    field_name = str(checkpoint.get("field") or checkpoint.get("check") or checkpoint.get("id") or "").strip()
    notes = [str(item).strip() for item in (hint.get("notes") or []) if str(item).strip()]
    note_text = "；".join(notes[:2])
    observed = [str(item).strip() for item in (hint.get("observed_labels") or []) if str(item).strip()]
    observed_text = "、".join(observed[:3])
    evidence = str(hint.get("evidence") or "").strip() or "字段提示器未返回可直接引用的原文片段。"
    section_label = str(hint.get("_instance_name") or hint.get("_section_type") or "当前文书").strip()
    confidence = str(hint.get("confidence") or "").strip() or "medium"
    reason_code = str(hint.get("reason") or "").strip() or "heuristic_match"
    original_result = str(hint.get("_formal_qc_original_suggested_result") or "").strip()
    if result == "fail":
        headline = f"{checker_label}已可直接判定「{field_name}」存在问题"
        recommendation = "建议优先人工复核该字段及其对应文书。"
    else:
        headline = f"{checker_label}显示「{field_name}」已满足要求"
        recommendation = "当前字段提示未发现异常，可将模型资源留给未决检查点。"
    basis_parts = [
        f"字段提示结果={result}",
        f"confidence={confidence}",
        f"reason={reason_code}",
        f"命中文书={section_label}",
    ]
    if formal_engine:
        basis_parts.append(f"engine={formal_engine}")
    if original_result:
        basis_parts.append(f"原始提示结果={original_result}")
    if candidate_count > 1:
        basis_parts.append(f"命中 section={candidate_count}")
    if observed_text:
        basis_parts.append(f"标签={observed_text}")
    if note_text:
        basis_parts.append(note_text)
    return (
        f"结论：[{label}] {headline}\n"
        f"人话解释：该检查点先走{checker_label}，当前结果可直接复用，无需等待完整 LLM 推理。\n"
        f"判定依据：{'；'.join(basis_parts)}\n"
        f"病历具体情况：{evidence}\n"
        f"建议：{recommendation}"
    )


def _build_platform_finding(
    *,
    cp_id: str,
    result: str,
    reasoning: str,
    recommendation: str,
    kb_query_hints: list[str],
    cp_info: dict[str, Any],
    review_type: str,
    unit_name: str,
    unit_idx: int,
    selected_section_ids: list[str] | None = None,
    qc_verifier_context: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
    case_evidence_quote: str | None = None,
) -> dict[str, Any] | None:
    if result in ("pass", "na"):
        return None
    cp_check = str(cp_info.get("check") or "").strip()
    cp_severity = str(cp_info.get("severity") or "").strip()
    cp_rule_ref = str(cp_info.get("rule_ref") or "")
    cp_reference = str(cp_info.get("reference") or "")
    cp_source = str(cp_info.get("source") or "inline")
    finding_type = {
        "fail": "issue",
        "needs_plan": "needs_plan",
    }.get(result, "insufficient_info")
    title_text = cp_check or reasoning[:60] if reasoning else cp_id
    join_keys = _resolve_platform_join_keys(
        selected_section_ids=selected_section_ids,
        qc_verifier_context=qc_verifier_context,
    )
    trigger_condition = {
        "checkpoint_id": cp_id, "check": cp_check, "severity": cp_severity,
        "rule_ref": cp_rule_ref, "reference": cp_reference, "source": cp_source,
    }
    if join_keys.get("_section_id"):
        trigger_condition["section_id"] = join_keys["_section_id"]
    if join_keys.get("_chart_document_id"):
        trigger_condition["chart_document_id"] = join_keys["_chart_document_id"]
    if join_keys.get("_chart_section_id"):
        trigger_condition["chart_section_id"] = join_keys["_chart_section_id"]
    if join_keys.get("_source_file_id"):
        trigger_condition["source_file_id"] = join_keys["_source_file_id"]
    case_evidence_quote = str(case_evidence_quote or "").strip()
    if case_evidence_quote:
        trigger_condition["evidence_spans"] = [case_evidence_quote]
    finding = {
        "finding_type": finding_type,
        "risk_level": _severity_to_risk(cp_severity),
        "confidence_score": _default_platform_confidence(result, cp_severity),
        "title": f"[{unit_name}] {cp_id}: {title_text}",
        "reasoning_path": reasoning,
        "recommendation": recommendation,
        "trigger_conditions": [trigger_condition],
        "evidence_queries": [str(h) for h in kb_query_hints if str(h).strip()],
        "dedupe_key": f"{unit_name}::{cp_id}",
        "review_type": review_type,
        "rule_ref": cp_rule_ref,
        "reference": cp_reference,
        "source": cp_source,
        "_checkpoint_id": cp_id,
        "_checkpoint_severity": cp_severity,
        "_checkpoint_evidence": "",
    }
    evidence_candidates = _v2_direct_evidence_candidates(
        state=state,
        quote_text=case_evidence_quote,
        cp_info=cp_info,
        join_keys=join_keys,
        selected_section_ids=selected_section_ids,
    )
    if evidence_candidates:
        finding["_evidence_candidates"] = evidence_candidates
    record_unit_lineage(state, finding, str(unit_name), unit_idx)
    finding.update(join_keys)
    return finding


def _v2_direct_evidence_candidates(
    *,
    state: dict[str, Any] | None,
    quote_text: str,
    cp_info: dict[str, Any],
    join_keys: dict[str, str],
    selected_section_ids: list[str] | None,
) -> list[dict[str, Any]]:
    facts_contract_id = str((state or {}).get("facts_contract_id") or "").strip()
    if facts_contract_id != "chart_qc_inpatient_v2":
        return []
    quote_text = str(quote_text or "").strip()
    if not quote_text:
        return []

    paragraph_id = (
        join_keys.get("_chart_section_id")
        or join_keys.get("_section_id")
        or (selected_section_ids or [""])[0]
        or "chart_qc_case_anchor"
    )
    candidates: list[dict[str, Any]] = [
        {
            "_evidence_source": "case",
            "source_scope": "case",
            "source_kind": "chart_section",
            "source_id": join_keys.get("_chart_section_id") or join_keys.get("_section_id") or None,
            "doc_title": "病历原文",
            "paragraph_id": paragraph_id,
            "text": quote_text,
        }
    ]

    reference_text = " ".join(
        str(cp_info.get(key) or "").strip()
        for key in ("reference", "check", "rule_ref")
        if str(cp_info.get(key) or "").strip()
    ).strip()
    if reference_text:
        candidates.append(
            {
                "_evidence_source": "kb",
                "source_scope": "kb",
                "source_kind": "kb",
                "source_id": str(cp_info.get("source") or "chart_qc_rule_catalog"),
                "doc_title": str(cp_info.get("source") or "病历质控规则目录"),
                "paragraph_id": str(cp_info.get("rule_ref") or cp_info.get("id") or "rule_catalog_entry"),
                "text": reference_text,
            }
        )
    return candidates


def _resolve_platform_join_keys(
    *,
    selected_section_ids: list[str] | None,
    qc_verifier_context: dict[str, Any] | None,
) -> dict[str, str]:
    context = qc_verifier_context if isinstance(qc_verifier_context, dict) else {}
    if not context:
        return {}
    chart_document_by_section = context.get("chart_document_id_by_section_id")
    chart_section_by_section = context.get("chart_section_id_by_section_id")
    source_file_by_section = context.get("source_file_id_by_section_id")
    if not isinstance(chart_document_by_section, dict):
        chart_document_by_section = {}
    if not isinstance(chart_section_by_section, dict):
        chart_section_by_section = {}
    if not isinstance(source_file_by_section, dict):
        source_file_by_section = {}
    for raw_section_id in selected_section_ids or []:
        section_id = str(raw_section_id or "").strip()
        if not section_id:
            continue
        chart_document_id = str(chart_document_by_section.get(section_id) or "").strip()
        chart_section_id = str(chart_section_by_section.get(section_id) or "").strip()
        source_file_id = str(source_file_by_section.get(section_id) or "").strip()
        if chart_document_id or chart_section_id or source_file_id:
            join_keys: dict[str, str] = {"_section_id": section_id}
            if chart_document_id:
                join_keys["_chart_document_id"] = chart_document_id
            if chart_section_id:
                join_keys["_chart_section_id"] = chart_section_id
            if source_file_id:
                join_keys["_source_file_id"] = source_file_id
            return join_keys
    return {}


def _resolve_deterministic_checkpoint_results(
    *,
    checkpoints: list[dict[str, Any]],
    section_files: list[dict[str, Any]],
    selected_section_ids: list[str],
    review_type: str,
    unit_name: str,
    unit_idx: int,
    qc_verifier_context: dict[str, Any] | None = None,
    deterministic_hint_policy: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    normalized_results: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    hint_result_by_id: dict[str, str] = {}
    policy = deterministic_hint_policy if isinstance(deterministic_hint_policy, dict) else {}
    fail_confidence_min = str(policy.get("fail_confidence_min") or _HYBRID_FAIL_MIN_CONFIDENCE)
    pass_confidence_min = str(policy.get("pass_confidence_min") or _HYBRID_PASS_MIN_CONFIDENCE)
    for checkpoint in checkpoints:
        if not _supports_deterministic_hybrid(checkpoint):
            continue
        chosen_hint, all_candidates = _pick_deterministic_hint_for_checkpoint(
            checkpoint=checkpoint,
            section_files=section_files,
            selected_section_ids=selected_section_ids,
            fail_confidence_min=fail_confidence_min,
            pass_confidence_min=pass_confidence_min,
        )
        if chosen_hint is None:
            continue
        cp_id = str(checkpoint.get("id") or "").strip()
        result = str(chosen_hint.get("suggested_result") or "").strip()
        formal_engine = str(chosen_hint.get("_formal_qc_engine") or "").strip()
        deterministic_source = "deterministic_formal_qc" if formal_engine else "deterministic_hint"
        reasoning = _render_deterministic_hint_reasoning(
            checkpoint=checkpoint,
            hint=chosen_hint,
            candidate_count=len(all_candidates),
        )
        recommendation = str(checkpoint.get("suggestion") or "").strip() if result == "fail" else ""
        normalized = {
            "id": cp_id,
            "result": result,
            "reasoning": reasoning,
            "recommendation": recommendation,
            "severity": str(checkpoint.get("severity") or "").strip(),
            "source": deterministic_source,
            "confidence": _hint_confidence_score(
                result,
                str(chosen_hint.get("confidence") or ""),
                str(checkpoint.get("severity") or ""),
            ),
            "kb_query_hints": [],
        }
        if formal_engine:
            normalized["deterministic_engine"] = formal_engine
        normalized_results.append(normalized)
        hint_result_by_id[cp_id] = result
        finding = _build_platform_finding(
            cp_id=cp_id,
            result=result,
            reasoning=reasoning,
            recommendation=recommendation,
            kb_query_hints=[],
            cp_info=checkpoint,
            review_type=review_type,
            unit_name=unit_name,
            unit_idx=unit_idx,
            selected_section_ids=selected_section_ids,
            qc_verifier_context=qc_verifier_context,
            state=state,
            case_evidence_quote=str(chosen_hint.get("evidence") or ""),
        )
        if finding is not None:
            findings.append(finding)
    return normalized_results, findings, hint_result_by_id


def _formal_qc_unresolved_direct_action(checkpoint: dict[str, Any]) -> str:
    if _explicit_formal_qc_engine(checkpoint) is None:
        return ""
    formal_qc = checkpoint.get("deterministic_formal_qc")
    if not isinstance(formal_qc, dict):
        return ""
    action = str(formal_qc.get("unresolved_action") or "").strip().lower()
    if action in _FORMAL_QC_DIRECT_INSUFFICIENT_ACTIONS:
        return "insufficient_info"
    return ""


def _formal_qc_requires_llm_semantic_judgment(checkpoint: dict[str, Any]) -> bool:
    if _explicit_formal_qc_engine(checkpoint) is None:
        return False
    explicit = (
        checkpoint.get("formal_qc_missing_items")
        or checkpoint.get("formal_qc_required_items")
        or checkpoint.get("required_formal_qc_items")
    )
    if isinstance(explicit, list) and any(str(item or "").strip() for item in explicit):
        return False

    text = " ".join(
        str(checkpoint.get(key) or "")
        for key in ("check_rule", "rule_name", "check", "field")
    )
    normalized = re.sub(r"\s+", "", text)
    normalized = (
        normalized.replace(">=", "≥")
        .replace("<=", "≤")
        .replace("＞=", "≥")
        .replace("＜=", "≤")
        .replace("－", "-")
        .replace("—", "-")
    )
    return any(pattern in normalized for pattern in _FORMAL_QC_LLM_REQUIRED_PATTERNS)


def _dedupe_nonempty_text(values: list[str], *, limit: int = 12) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = re.sub(r"\s+", " ", str(value or "")).strip(" ;；。")
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
        if len(result) >= limit:
            break
    return result


def _split_formal_qc_check_rule(value: Any, *, limit: int = 20) -> list[str]:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return []
    normalized = text.replace("\n", "；")
    parts = re.split(r"[；;。]\s*", normalized)
    cleaned: list[str] = []
    for part in parts:
        item = re.sub(r"^\s*\d+\s*[.）、，,、]\s*", "", part).strip(" ;；。")
        if item:
            cleaned.append(item)
    return _dedupe_nonempty_text(cleaned, limit=limit)


_FORMAL_QC_IGNORED_FIELD_ITEMS = frozenset({"全病历", "默认符合", "默认“符合”", "默认\"符合\""})
_FORMAL_QC_ROLE_DISPLAY_LABELS = {
    "cover_sheet": ["病案首页", "住院病案首页"],
    "administrative_summary": ["病案首页", "住院病案首页"],
    "admission_record": ["入院记录"],
    "history_and_physical": ["入院记录"],
    "initial_progress_note": ["首次病程记录", "病程记录"],
    "daily_progress_note": ["病程记录"],
    "discharge_summary": ["出院记录"],
    "death_note": ["死亡记录"],
    "orders": ["医嘱单", "医嘱"],
    "diagnostic_report": ["检查检验报告单", "检查报告单", "检验报告单", "报告单"],
    "consent_form": ["知情同意书"],
    "procedure_note": ["手术记录", "操作记录"],
    "anesthesia_record": ["麻醉记录"],
    "anesthesia_preop_visit": ["麻醉术前访视记录"],
    "anesthesia_postop_visit": ["麻醉术后访视记录"],
    "surgical_safety_checklist": ["手术安全核查记录"],
    "surgical_count_sheet": ["手术清点记录"],
    "consultation_note": ["会诊记录"],
    "case_discussion_note": ["疑难病例讨论记录"],
    "transfusion_nursing_note": ["输血记录单", "输血护理记录"],
    "nursing_temperature_sheet": ["体温单"],
}


def _split_formal_qc_item_list(value: Any) -> list[str]:
    text = re.sub(r"[（(].*?[）)]", "", str(value or ""))
    text = re.sub(r"\s+", "", text).strip(" ;；。，,")
    if not text:
        return []
    text = (
        text.replace("或者可以分成", "、")
        .replace("可以分成", "、")
        .replace("分成", "")
        .replace("或者", "、")
        .replace("或", "、")
        .replace("和", "、")
        .replace("，", "、")
        .replace(",", "、")
        .replace("/", "、")
    )
    items: list[str] = []
    for raw in re.split(r"[、；;]+", text):
        item = raw.strip(" ;；。，,（）()")
        if item and item not in _FORMAL_QC_IGNORED_FIELD_ITEMS:
            items.append(item)
    return _dedupe_nonempty_text(items)


def _formal_qc_context_text(section_files: list[dict[str, Any]] | None) -> str:
    return "\n".join(
        str(section.get("text") or "")
        for section in section_files or []
        if isinstance(section, dict) and str(section.get("text") or "").strip()
    )


def _formal_qc_clause_triggered(
    clause: str,
    *,
    context_text: str,
    present_labels: set[str],
) -> bool:
    text = re.sub(r"\s+", "", str(clause or ""))
    context = re.sub(r"\s+", "", context_text)
    labels_text = "".join(present_labels)
    requirement_markers = ("应该有", "必须有", "需要有", "均应有", "应有")
    conditional_requirement = (
        "如果" in text
        or "<1天" in text
        or ("则" in text and any(marker in text for marker in requirement_markers))
        or ("时应该有" in text)
    )
    if not conditional_requirement:
        return True
    if "死亡" in text:
        return "死亡" in context or "死亡记录" in labels_text or "入院死亡" in labels_text
    if "手术" in text or "操作" in text:
        return bool(re.search(r"手术|操作", context + labels_text))
    if "麻醉" in text:
        return bool(re.search(r"全麻|全身麻醉|麻醉方式.*全|非局部麻醉", context))
    if "输血" in text:
        return "输血" in context + labels_text
    if "患方签字不是患者本人" in text:
        return "授权" in context or "委托" in context or "非患者本人" in context
    return False


def _formal_qc_clause_missing_items(
    clause: str,
    *,
    context_text: str,
    present_labels: set[str],
) -> list[str]:
    if not _formal_qc_clause_triggered(
        clause,
        context_text=context_text,
        present_labels=present_labels,
    ):
        return []
    text = re.sub(r"\s+", "", str(clause or "")).strip(" ;；。")
    if not text:
        return []

    present_field_items: list[str] = []
    for label in ("入院时间", "出院时间", "主要诊断", "住院天数"):
        if f"有{label}" in text:
            present_field_items.append(label)
    if present_field_items:
        return present_field_items

    signature_items: list[str] = []
    if "医师签字" in text:
        signature_items.append("医师签字")
    if "患方签字" in text:
        signature_items.append("患方签字")
    if "授权委托书" in text:
        signature_items.append("授权委托书")
    if signature_items:
        return _dedupe_nonempty_text(signature_items)

    if text.startswith("有") and 2 <= len(text) <= 12:
        return [text[1:]]

    for marker in ("应该有：", "必须有", "需要有", "应该有", "均应有", "应有"):
        if marker not in text:
            continue
        requirement = text.split(marker, 1)[1]
        requirement = requirement.replace("在病程记录中记录操作过程", "病程记录中的操作过程")
        return _split_formal_qc_item_list(requirement)
    return []


def _formal_qc_present_section_labels(section_files: list[dict[str, Any]] | None) -> set[str]:
    labels: set[str] = set()
    for section in section_files or []:
        if not isinstance(section, dict) or not str(section.get("text") or "").strip():
            continue
        for key in ("section_type", "instance_name", "semantic_role"):
            value = str(section.get(key) or "").strip()
            if value:
                compact = re.sub(r"\s+", "", value)
                labels.add(compact)
                for display in _FORMAL_QC_ROLE_DISPLAY_LABELS.get(value, []):
                    labels.add(re.sub(r"\s+", "", display))
    return labels


def _formal_qc_item_is_present(item: str, present_labels: set[str]) -> bool:
    compact_item = re.sub(r"\s+", "", str(item or ""))
    if not compact_item:
        return False
    for label in present_labels:
        if compact_item == label or compact_item in label or label in compact_item:
            return True
    return False


def _formal_qc_missing_items(
    checkpoint: dict[str, Any],
    *,
    section_files: list[dict[str, Any]] | None,
) -> list[str]:
    if _formal_qc_requires_llm_semantic_judgment(checkpoint):
        return []

    explicit = checkpoint.get("formal_qc_missing_items") or checkpoint.get("formal_qc_required_items") or checkpoint.get("required_formal_qc_items")
    if isinstance(explicit, list):
        items = [str(item or "").strip() for item in explicit]
        if items:
            return _dedupe_nonempty_text(items)

    field_items: list[str] = []
    rule_items: list[str] = []
    check_field = str(checkpoint.get("check_field") or checkpoint.get("field") or "").strip()
    if check_field:
        field_items.extend(_split_formal_qc_item_list(check_field))

    present_labels = _formal_qc_present_section_labels(section_files)
    context_text = _formal_qc_context_text(section_files)
    for clause in _split_formal_qc_check_rule(checkpoint.get("check_rule")):
        rule_items.extend(
            _formal_qc_clause_missing_items(
                clause,
                context_text=context_text,
                present_labels=present_labels,
            )
        )
    items: list[str] = [
        item for item in field_items
        if not any(str(rule_item).startswith(item) for rule_item in rule_items)
    ]
    items.extend(rule_items)

    missing_items = [
        item for item in _dedupe_nonempty_text(items, limit=40)
        if not _formal_qc_item_is_present(item, present_labels)
    ]
    return _dedupe_nonempty_text(missing_items, limit=40)


def _format_formal_qc_missing_list(items: list[str], *, limit: int = 8) -> str:
    visible = items[:limit]
    if not visible:
        return "未发现明确缺失"
    lines = ["缺失：", *[f"- {item}" for item in visible]]
    if len(items) > limit:
        lines.append(f"- 另有 {len(items) - limit} 项缺失")
    return "\n".join(lines)


_CONDITIONAL_DEFAULT_PASS_PHRASES = (
    "否则默认符合",
    "其他情况默认符合",
    "否则默认为符合",
    "其他情况默认为符合",
)


def _conditional_default_pass_phrase(checkpoint: dict[str, Any]) -> str:
    text = str(checkpoint.get("check_rule") or checkpoint.get("check") or "")
    normalized = re.sub(r"\s+", "", text)
    normalized = normalized.replace("“", "").replace("”", "").replace('"', "").replace("'", "")
    for phrase in _CONDITIONAL_DEFAULT_PASS_PHRASES:
        if phrase in normalized:
            return phrase
    return ""


def _apply_conditional_default_pass_result(
    *,
    checkpoint: dict[str, Any],
    result: str,
    reasoning: str,
    recommendation: str,
) -> tuple[str, str, str, str | None]:
    """Apply rules whose table text explicitly says non-trigger cases pass.

    These checkpoints define only their fail conditions. If LLM cannot prove a
    fail condition and returns insufficient, the rule's own fallback is pass.
    """
    phrase = _conditional_default_pass_phrase(checkpoint)
    if not phrase or not _result_is_insufficient(result):
        return result, reasoning, recommendation, None
    return (
        "pass",
        f"结论：[pass] 未发现规则列出的不符合情形，按规则“{phrase}”处理。",
        "",
        "conditional_rule_default",
    )


def _compact_qc_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or ""))


def _condition_obligation_not_triggered_reason(
    *,
    checkpoint: dict[str, Any],
    reasoning: str,
) -> str:
    rule_text = _compact_qc_text(
        " ".join(
            str(checkpoint.get(key) or "")
            for key in ("check_rule", "rule_name", "check")
        )
    )
    reason_text = _compact_qc_text(reasoning)
    if not rule_text or not reason_text:
        return ""

    if "全麻患者" in rule_text and "麻醉术前访视" in rule_text:
        if any(marker in reason_text for marker in ("局部麻醉", "非全麻", "不是全麻", "未采用全麻", "未行全麻")):
            return "患者非全麻，未触发全麻患者相关文书要求"

    negative_prefixes = ("未见", "未发现", "未使用", "未记录", "无", "没有", "不存在")

    def _has_negated_term(terms: tuple[str, ...]) -> bool:
        return any(f"{prefix}{term}" in reason_text for prefix in negative_prefixes for term in terms)

    if "诊断中有手术并发症" in rule_text and _has_negated_term(("手术并发症", "并发症相关诊断")):
        return "未见手术并发症诊断，未触发并发症风险评估缺陷条件"

    special_drug_terms = (
        "特殊使用级抗生素",
        "特殊使用级抗菌药",
        "特殊药物",
        "抗肿瘤药物",
        "免疫制剂",
        "靶向药物",
        "大剂量激素",
        "贵重药品",
    )
    if (
        any(term in rule_text for term in special_drug_terms)
        and ("知情同意书" in rule_text or "会诊" in rule_text or "病程记录" in rule_text)
        and _has_negated_term(special_drug_terms)
    ):
        return "未见规则列出的特殊药物使用，未触发相应知情同意或会诊记录要求"

    return ""


def _apply_condition_obligation_na_as_pass_result(
    *,
    checkpoint: dict[str, Any],
    result: str,
    reasoning: str,
    recommendation: str,
) -> tuple[str, str, str, str | None]:
    if str(result or "").strip().lower() != "na":
        return result, reasoning, recommendation, None
    not_triggered_reason = _condition_obligation_not_triggered_reason(
        checkpoint=checkpoint,
        reasoning=reasoning,
    )
    if not not_triggered_reason:
        return result, reasoning, recommendation, None
    check_rule = str(checkpoint.get("check_rule") or checkpoint.get("check") or "").strip()
    basis = f"规则={check_rule}" if check_rule else "规则为条件义务检查"
    return (
        "pass",
        (
            f"结论：[pass] {not_triggered_reason}，按符合处理。\n"
            "人话解释：该检查点属于“满足特定条件时必须具备相应记录/文书”的条件义务；"
            "当前病历显示触发条件不存在，因此不是不适用，而是未发现该项缺陷。\n"
            f"判定依据：{basis}\n"
            f"病历具体情况：{reasoning}"
        ),
        "",
        "conditional_na_as_pass",
    )


def _resolve_unresolved_formal_qc_results(
    *,
    checkpoints: list[dict[str, Any]],
    unit_name: str,
    review_type: str,
    unit_idx: int,
    section_files: list[dict[str, Any]] | None = None,
    selected_section_ids: list[str] | None = None,
    qc_verifier_context: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    normalized_results: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    direct_by_id: dict[str, str] = {}
    for checkpoint in checkpoints:
        if _formal_qc_unresolved_direct_action(checkpoint) != "insufficient_info":
            continue
        if _formal_qc_requires_llm_semantic_judgment(checkpoint):
            continue
        cp_id = str(checkpoint.get("id") or "").strip()
        if not cp_id:
            continue
        missing_items = _formal_qc_missing_items(checkpoint, section_files=section_files)
        missing_text = _format_formal_qc_missing_list(missing_items)
        has_missing = bool(missing_items)
        result = "fail" if has_missing else "insufficient_info"
        label = "issue" if has_missing else "insufficient"
        reasoning = f"结论：[{label}] {missing_text}"
        if has_missing:
            reasoning = f"{reasoning}\n病历具体情况：未找到上述必需形式质控内容。"
        recommendation = "请补充上述缺失内容。" if missing_items else "未发现明确缺失。"
        normalized_results.append(
            _build_normalized_result(
                cp_id=cp_id,
                result=result,
                reasoning=reasoning,
                recommendation=recommendation,
                severity=str(checkpoint.get("severity") or "").strip(),
                source="deterministic_formal_qc_missing" if has_missing else "deterministic_formal_qc_unresolved",
                confidence=_default_platform_confidence(result, str(checkpoint.get("severity") or "")),
                kb_query_hints=[],
                missing_required_inputs=missing_items,
            )
        )
        direct_by_id[cp_id] = result
        if has_missing:
            finding = _build_platform_finding(
                cp_id=cp_id,
                result=result,
                reasoning=reasoning,
                recommendation=recommendation,
                kb_query_hints=[],
                cp_info=checkpoint,
                review_type=review_type,
                unit_name=unit_name,
                unit_idx=unit_idx,
                selected_section_ids=selected_section_ids,
                qc_verifier_context=qc_verifier_context,
                state=state,
            )
            if finding is not None:
                findings.append(finding)
    return normalized_results, findings, direct_by_id


def _resolve_chart_qc_0519_deterministic_results(
    *,
    unit: dict[str, Any],
    checkpoints: list[dict[str, Any]],
    section_files: list[dict[str, Any]],
    role_map: dict[str, list[str]],
    review_type: str,
    unit_name: str,
    unit_idx: int,
    selected_section_ids: list[str] | None = None,
    qc_verifier_context: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    normalized_results: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    resolved_by_id: dict[str, str] = {}
    for checkpoint in checkpoints:
        deterministic = resolve_chart_qc_0519_checkpoint(
            unit=unit,
            checkpoint=checkpoint,
            section_files=section_files,
            role_map=role_map,
            state=state,
        )
        if not deterministic:
            continue
        cp_id = str(deterministic.get("id") or checkpoint.get("id") or "").strip()
        if not cp_id:
            continue
        result = str(deterministic.get("result") or "insufficient_info").strip()
        reasoning = str(deterministic.get("reasoning") or "").strip()
        recommendation = str(deterministic.get("recommendation") or "").strip()
        source = str(deterministic.get("source") or "deterministic_0519").strip()
        missing_inputs = [
            str(item).strip()
            for item in deterministic.get("missing_required_inputs") or []
            if str(item).strip()
        ]
        normalized_results.append(
            _build_normalized_result(
                cp_id=cp_id,
                result=result,
                reasoning=reasoning,
                recommendation=recommendation,
                severity=str(checkpoint.get("severity") or "").strip(),
                source=source,
                confidence=(
                    float(deterministic["confidence"])
                    if isinstance(deterministic.get("confidence"), (int, float))
                    else _default_platform_confidence(result, str(checkpoint.get("severity") or ""))
                ),
                kb_query_hints=[],
                missing_required_inputs=missing_inputs,
            )
        )
        resolved_by_id[cp_id] = result
        finding = _build_platform_finding(
            cp_id=cp_id,
            result=result,
            reasoning=reasoning,
            recommendation=recommendation,
            kb_query_hints=[],
            cp_info=checkpoint,
            review_type=review_type,
            unit_name=unit_name,
            unit_idx=unit_idx,
            selected_section_ids=selected_section_ids,
            qc_verifier_context=qc_verifier_context,
            state=state,
            case_evidence_quote=str(deterministic.get("evidence") or ""),
        )
        if finding is not None:
            if missing_inputs:
                finding["missing_required_inputs"] = missing_inputs[:20]
            findings.append(finding)
    return normalized_results, findings, resolved_by_id


def _checkpoint_uses_full_relevant_sections(checkpoint: dict[str, Any]) -> bool:
    for selector in checkpoint.get("evidence_selectors") or []:
        if isinstance(selector, dict) and str(selector.get("type") or "").strip() == "full_relevant_sections":
            return True
    return False


def _build_llm_checkpoint_batches(
    checkpoints: list[dict[str, Any]],
    *,
    max_checkpoints_per_batch: int,
) -> list[list[dict[str, Any]]]:
    """Build LLM batches while isolating full-section evidence checkpoints.

    full_relevant_sections checkpoints need their own prompt budget; otherwise
    nearby keyword-window checkpoints can consume the shared cap and make the
    full-section path fall back to the old whole-unit context.
    """
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    cap = max(1, int(max_checkpoints_per_batch or 1))
    for checkpoint in checkpoints:
        if _checkpoint_uses_full_relevant_sections(checkpoint):
            if current:
                batches.append(current)
                current = []
            batches.append([checkpoint])
            continue
        current.append(checkpoint)
        if len(current) >= cap:
            batches.append(current)
            current = []
    if current:
        batches.append(current)
    return batches


def _resolve_default_checkpoint_outcomes(
    *,
    unit: dict[str, Any],
    checkpoints: list[dict[str, Any]],
    selected_section_ids: list[str] | None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Emit declarative default outcomes before deterministic/LLM paths.

    This is intentionally narrow: it supports conservative pass/na/insufficient
    declarations, and refuses direct issue outcomes so a rule table cannot
    silently create fail findings without evidence.
    """
    outcomes: list[dict[str, Any]] = []
    resolved_by_id: dict[str, str] = {}
    allowed_public_statuses = {"pass", "na", "insufficient_info", "insufficient"}
    for checkpoint in checkpoints:
        config = checkpoint.get("default_outcome")
        if not isinstance(config, dict) or not bool(config.get("enabled")):
            continue
        cp_id = str(checkpoint.get("id") or checkpoint.get("checkpoint_id") or "").strip()
        if not cp_id:
            continue
        raw_status = str(config.get("status") or config.get("raw_result") or "pass").strip().lower()
        if raw_status not in allowed_public_statuses:
            logger.warning("Ignoring unsafe default_outcome status=%s checkpoint=%s", raw_status, cp_id)
            continue
        raw_result = str(config.get("raw_result") or raw_status).strip().lower()
        if raw_result not in allowed_public_statuses:
            raw_result = raw_status
        internal_status = map_raw_result_to_status(raw_status)
        source = str(config.get("source") or "rule_table_default").strip() or "rule_table_default"
        reason = str(
            config.get("reason")
            or "规则配置声明该检查点可直接给出默认结论；本项未调用 LLM。"
        ).strip()
        outcome = emit_outcome(
            unit=unit,
            checkpoint=checkpoint,
            raw_result=raw_result,
            status=internal_status,
            source=source,
            confidence=None,
            rationale=reason,
            selected_section_ids=selected_section_ids,
        )
        conclusion = str(config.get("conclusion") or "").strip()
        if conclusion:
            outcome["conclusion"] = conclusion
        outcome["reason"] = reason
        outcome["default_outcome_policy_source"] = str(config.get("policy_source") or "").strip()
        outcomes.append(outcome)
        resolved_by_id[cp_id] = raw_result
    return outcomes, resolved_by_id


def _runtime_deterministic_policy_from_legacy_bool(enabled: bool) -> dict[str, Any]:
    defaults = HYBRID_DETERMINISTIC_HINT_POLICY
    return {
        "enabled": bool(enabled),
        "hint_source": defaults["hint_source"],
        "fail_confidence_min": defaults["fail_confidence_min"],
        "pass_confidence_min": defaults["pass_confidence_min"],
        "unresolved_action": defaults["unresolved_action"],
        "policy_source": "legacy_bool_fallback",
        "warnings": [],
        "audit_events": [],
    }


def log_deterministic_hint_policy_diagnostics(
    policy: dict[str, Any],
    *,
    context: dict[str, Any],
) -> None:
    base_context = {
        **context,
        "policy_source": policy.get("policy_source"),
        "enabled": policy.get("enabled"),
    }
    for warning in policy.get("warnings") or []:
        payload = dict(base_context)
        if isinstance(warning, dict):
            payload.update(warning)
        else:
            payload["warning"] = warning
        logger.warning("deterministic_hint_policy warning %s", payload)
    for audit_event in policy.get("audit_events") or []:
        payload = dict(base_context)
        if isinstance(audit_event, dict):
            payload.update(audit_event)
        else:
            payload["event"] = audit_event
        payload.setdefault("policy_source", policy.get("policy_source"))
        audit_logger.warning("deterministic_hint_policy audit_event %s", payload)


def _resolve_standalone_deterministic_policy(
    *,
    deterministic_hint_policy: dict[str, Any] | None,
    hybrid_deterministic_first: bool,
    unit_name: str,
) -> dict[str, Any]:
    if isinstance(deterministic_hint_policy, dict):
        policy = dict(deterministic_hint_policy)
        policy["warnings"] = list(policy.get("warnings") or [])
        policy["audit_events"] = list(policy.get("audit_events") or [])
        policy_enabled = bool(policy.get("enabled"))
        if policy_enabled != bool(hybrid_deterministic_first):
            policy["warnings"].append(
                {
                    "code": "deterministic_hint_policy.legacy_bool_conflict",
                    "policy_enabled": policy_enabled,
                    "legacy_hybrid_deterministic_first": bool(hybrid_deterministic_first),
                }
            )
            logger.warning(
                "deterministic_hint_policy overrides legacy hybrid bool for unit=%s policy_enabled=%s legacy=%s",
                unit_name,
                policy_enabled,
                bool(hybrid_deterministic_first),
            )
        return policy
    return _runtime_deterministic_policy_from_legacy_bool(hybrid_deterministic_first)


def execute_review_unit_standalone(
    *,
    unit: dict,
    unit_idx: int,
    section_files: list[dict],
    role_map: dict[str, list[str]],
    patient_facts: dict,
    clinical_facts: dict,
    clinical_intent: str,
    logic_notes: str,
    review_type: str,
    state: dict,
    settings: Any,
    total_units: int = 1,
    hybrid_deterministic_first: bool = False,
    deterministic_hint_policy: dict[str, Any] | None = None,
    formal_rules_by_checkpoint: dict[str, dict[str, Any]] | None = None,
    evidence_selection_policy: dict[str, Any] | None = None,
) -> tuple[list[dict], list[dict], list[dict]]:
    """Execute a single review-type reasoning unit. Shared by pipeline and dry-run.

    Returns (findings, checkpoint_outcomes, unit_llm_events).
    Does NOT handle document (summary/education) units.
    """
    unit_name = unit.get("unit_name", f"unit_{unit_idx}")
    checkpoints = unit.get("checkpoints") or []
    all_cp = [
        _expand_formal_checkpoint(cp, formal_rules_by_checkpoint)
        for cp in checkpoints
        if isinstance(cp, dict)
    ]
    unit_llm_events: list[dict] = []
    _raise_if_cancel_requested(state)
    deterministic_policy = _resolve_standalone_deterministic_policy(
        deterministic_hint_policy=deterministic_hint_policy,
        hybrid_deterministic_first=hybrid_deterministic_first,
        unit_name=str(unit_name),
    )

    logger.info("Executing reasoning unit %d/%d: %s (review, %d checkpoints)",
                unit_idx + 1, total_units, unit_name, len(all_cp))
    unit_t0 = time.monotonic()
    unit_label = _unit_progress_label(unit_idx, total_units, str(unit_name))
    _emit_reasoning_progress(
        state,
        status="start",
        label=unit_label,
        detail=f"开始检查 {len(all_cp)} 个质控点",
        node="run_reasoning_units.unit",
        unit_idx=unit_idx,
        total_units=total_units,
    )

    # --- Phase C: Precondition short-circuit ---
    pc_outcomes, short_circuit = _check_preconditions(unit, patient_facts, clinical_facts)
    if short_circuit:
        _emit_reasoning_progress(
            state,
            status="skip",
            label=unit_label,
            detail="前置条件不满足，跳过该质控单元",
            elapsed_s=time.monotonic() - unit_t0,
            node="run_reasoning_units.unit",
            unit_idx=unit_idx,
            total_units=total_units,
        )
        return [], pc_outcomes, []

    section_texts, section_ids, missing_required_roles = _select_sections(
        unit, section_files, role_map,
    )
    qc_verifier_context = state.get("qc_verifier_context") if isinstance(state, dict) else None
    checkpoint_outcomes: list[dict] = []

    default_outcomes, default_by_id = _resolve_default_checkpoint_outcomes(
        unit=unit,
        checkpoints=all_cp,
        selected_section_ids=section_ids,
    )
    if default_outcomes:
        checkpoint_outcomes.extend(default_outcomes)
        all_cp = [
            cp for cp in all_cp
            if str(cp.get("id") or cp.get("checkpoint_id") or "").strip() not in default_by_id
        ]
        logger.info(
            "  [%s] default_outcome resolved %d checkpoints before section-role gating",
            unit_name[:10], len(default_outcomes),
        )

    # --- Phase E: required section roles must all be covered (role-wise AND) ---
    # Configuration errors (unknown role) are caught at compile time by the
    # validator; here we treat a missing role as "信息不足" — the doctor's
    # blueprint asked for this material, but the uploaded chart doesn't have
    # it. Emit insufficient outcomes for every checkpoint and skip the LLM.
    if missing_required_roles:
        insufficient_outcomes: list[dict] = []
        missing_labels = [
            f"{m['display_name']}({m['semantic_role']})"
            for m in missing_required_roles
        ]
        rationale = "缺少必看病历类别，无法判断：" + "、".join(missing_labels)
        missing_flat = [
            f"section:{m['semantic_role']}:{m['display_name']}"
            for m in missing_required_roles
        ]
        for cp in all_cp:
            insufficient_outcomes.append(emit_outcome(
                unit=unit, checkpoint=cp,
                raw_result="insufficient",
                status="insufficient",
                source="completion_policy",
                rationale=rationale,
                selected_section_ids=section_ids,
                missing_required_inputs=missing_flat,
            ))
        logger.info(
            "  [%s] skipped LLM: missing required section roles %s",
            unit_name[:10], missing_labels,
        )
        _emit_reasoning_progress(
            state,
            status="skip",
            label=unit_label,
            detail=rationale,
            elapsed_s=time.monotonic() - unit_t0,
            node="run_reasoning_units.unit",
            unit_idx=unit_idx,
            total_units=total_units,
        )
        checkpoint_outcomes.extend(insufficient_outcomes)
        return [], checkpoint_outcomes, []

    fact_data, matched_fact_paths, missing_required_facts = _select_facts(unit, patient_facts, clinical_facts)
    unit_fact_pack = _build_unit_fact_pack(unit, patient_facts, clinical_facts, state)

    _MAX_CPS_PER_BATCH = 3
    merged_results: list[dict] = []
    merged_findings: list[dict] = []
    batch_id_map: dict[str, str] = {}

    lookup_missing_cps = [
        cp for cp in all_cp
        if isinstance(cp, dict) and cp.get("_formal_rule_lookup_missing") is True
    ]
    if lookup_missing_cps:
        checkpoint_outcomes.extend(
            _formal_rule_lookup_missing_outcomes(
                unit=unit,
                unit_name=str(unit_name),
                unit_idx=unit_idx,
                review_type=review_type,
                checkpoints=lookup_missing_cps,
                selected_section_ids=section_ids,
                state=state,
            )
        )
        missing_ids = {
            str(cp.get("id") or cp.get("checkpoint_id") or "")
            for cp in lookup_missing_cps
        }
        all_cp = [
            cp for cp in all_cp
            if str(cp.get("id") or cp.get("checkpoint_id") or "") not in missing_ids
        ]

    llm_checkpoints = list(all_cp)
    chart_0519_results, chart_0519_findings, chart_0519_by_id = _resolve_chart_qc_0519_deterministic_results(
        unit=unit,
        checkpoints=llm_checkpoints,
        section_files=section_files,
        role_map=role_map,
        review_type=review_type,
        unit_name=unit_name,
        unit_idx=unit_idx,
        selected_section_ids=section_ids,
        qc_verifier_context=qc_verifier_context,
        state=state,
    )
    if chart_0519_results:
        merged_results.extend(chart_0519_results)
        merged_findings.extend(chart_0519_findings)
        llm_checkpoints = [
            cp for cp in llm_checkpoints
            if str(cp.get("id") or "").strip() not in chart_0519_by_id
        ]
        logger.info(
            "  [%s] chart_qc_0519 deterministic resolved %d checkpoints before generic hints/LLM",
            unit_name[:10],
            len(chart_0519_results),
        )

    if bool(deterministic_policy.get("enabled")):
        deterministic_results, deterministic_findings, deterministic_by_id = (
            _resolve_deterministic_checkpoint_results(
                checkpoints=llm_checkpoints,
                section_files=section_files,
                selected_section_ids=section_ids,
                review_type=review_type,
                unit_name=unit_name,
                unit_idx=unit_idx,
                qc_verifier_context=qc_verifier_context,
                deterministic_hint_policy=deterministic_policy,
                state=state,
            )
        )
        if deterministic_results:
            merged_results.extend(deterministic_results)
            merged_findings.extend(deterministic_findings)
            llm_checkpoints = [
                cp for cp in llm_checkpoints
                if str(cp.get("id") or "").strip() not in deterministic_by_id
            ]
            logger.info(
                "  [%s] hybrid deterministic resolved %d/%d checkpoints before LLM",
                unit_name[:10], len(deterministic_results), len(all_cp),
            )

    formal_unresolved_results, formal_unresolved_findings, formal_unresolved_by_id = _resolve_unresolved_formal_qc_results(
        checkpoints=llm_checkpoints,
        unit_name=str(unit_name),
        review_type=review_type,
        unit_idx=unit_idx,
        section_files=section_files,
        selected_section_ids=section_ids,
        qc_verifier_context=qc_verifier_context,
        state=state,
    )
    if formal_unresolved_results:
        merged_results.extend(formal_unresolved_results)
        merged_findings.extend(formal_unresolved_findings)
        llm_checkpoints = [
            cp for cp in llm_checkpoints
            if str(cp.get("id") or "").strip() not in formal_unresolved_by_id
        ]
        logger.info(
            "  [%s] formal QC direct insufficient resolved %d checkpoints before LLM",
            unit_name[:10], len(formal_unresolved_results),
        )

    if llm_checkpoints and any(_explicit_formal_qc_engine(cp) for cp in all_cp):
        _emit_reasoning_progress(
            state,
            status="progress",
            label=unit_label,
            detail=(
                f"形式质控规则阶段已完成，"
                f"剩余 {len(llm_checkpoints)} 个质控点进入 LLM 语义判断"
            ),
            elapsed_s=time.monotonic() - unit_t0,
            node="run_reasoning_units.unit",
            unit_idx=unit_idx,
            total_units=total_units,
        )

    batch_list = _build_llm_checkpoint_batches(
        llm_checkpoints,
        max_checkpoints_per_batch=_MAX_CPS_PER_BATCH,
    ) if llm_checkpoints else []

    for batch_idx, batch_cps in enumerate(batch_list):
        _raise_if_cancel_requested(state)
        cp_ids = [cp.get("id", "") for cp in batch_cps]
        bid = f"{batch_idx + 1}/{len(batch_list)}"
        for cid in cp_ids:
            batch_id_map[cid] = bid
        logger.info("  [%s] batch %d/%d: %s", unit_name[:10], batch_idx + 1, len(batch_list), cp_ids)
        batch_label = f"{unit_name} 批次 {batch_idx + 1}/{len(batch_list)}"
        _emit_reasoning_progress(
            state,
            status="start",
            label=batch_label,
            detail="调用 LLM 检查：" + "、".join(str(cp_id) for cp_id in cp_ids if cp_id),
            node="run_reasoning_units.batch",
            unit_idx=unit_idx,
            total_units=total_units,
        )
        batch_t0 = time.monotonic()
        batch_unit = dict(unit, checkpoints=batch_cps, _batch_id=bid)
        selector_result = select_checkpoint_evidence_snippets(
            unit=batch_unit,
            checkpoints=batch_cps,
            section_files=section_files,
            role_map=role_map,
            policy=evidence_selection_policy,
            fallback_section_texts=section_texts,
        )
        selected_evidence_text = ""
        prompt_section_texts = section_texts
        selector_trace = selector_result.get("trace") if selector_result.get("enabled") else None
        if selector_result.get("use_selected_evidence"):
            selected_evidence_text = str(selector_result.get("prompt_text") or "")
            prompt_section_texts = ""
        prompt = _assemble_prompt(
            unit=batch_unit, clinical_intent=clinical_intent, logic_notes=logic_notes,
            section_texts=prompt_section_texts, fact_data=fact_data, unit_fact_pack=unit_fact_pack,
            selected_evidence_text=selected_evidence_text,
        )
        source_context = {
            "source_kind": "review_run",
            "source_id": str(state.get("run_id") or "unknown"),
            "run_id": state.get("run_id"),
            "config_version": state.get("llm_config_version"),
            "facts_contract_id": state.get("facts_contract_id"),
            "catalog_hash": state.get("catalog_hash"),
            "review_type": review_type,
            "capability_type": state.get("current_capability_type"),
        }
        defer_parse_diagnostic = _is_chart_qc_reasoning_context(state, review_type)
        try:
            llm_response, llm_event = _call_llm(
                prompt,
                batch_unit,
                settings,
                source_context=source_context,
            )
            unit_llm_events.append(llm_event)
            if selector_trace:
                llm_event["checkpoint_evidence_selector"] = selector_trace
            parsed_event = llm_event
            parsed = _parse_review_response(
                llm_response,
                batch_unit,
                review_type,
                unit_idx,
                checkpoints=batch_cps,
                selected_section_ids=section_ids,
                qc_verifier_context=qc_verifier_context,
                state=state,
                model_name=str(llm_event.get("model_name") or ""),
                record_diagnostic=not defer_parse_diagnostic,
            )
            if _should_retry_chart_qc_parse_failure(parsed, review_type=review_type, state=state):
                llm_event["parse_ok"] = False
                llm_event["error_code"] = parsed.get("error_code")
                llm_event["validation_error"] = parsed.get("validation_error")
                llm_event["parse_detail"] = parsed.get("parse_detail")
                llm_event["parse_retry_attempted"] = True
                llm_event["parse_retry_superseded"] = True
                retry_unit = dict(batch_unit, _retry_reason="json_parse_failure")
                retry_prompt = _append_chart_qc_json_retry_contract(
                    prompt,
                    error_code=str(parsed.get("error_code") or ""),
                )
                retry_response, retry_event = _call_llm(
                    retry_prompt,
                    retry_unit,
                    settings,
                    source_context={
                        **source_context,
                        "retry_attempt": 1,
                        "retry_reason": "json_parse_failure",
                        "retry_of_batch_id": bid,
                    },
                )
                retry_event["retry_attempt"] = 1
                retry_event["retry_of_error_code"] = parsed.get("error_code")
                unit_llm_events.append(retry_event)
                if selector_trace:
                    retry_event["checkpoint_evidence_selector"] = selector_trace
                parsed_event = retry_event
                retry_parsed = _parse_review_response(
                    retry_response,
                    retry_unit,
                    review_type,
                    unit_idx,
                    checkpoints=batch_cps,
                    selected_section_ids=section_ids,
                    qc_verifier_context=qc_verifier_context,
                    state=state,
                    model_name=str(retry_event.get("model_name") or ""),
                    record_diagnostic=True,
                )
                if retry_parsed.get("parsed_ok", True):
                    llm_event["parse_retry_recovered"] = True
                    retry_event["parse_retry_success"] = True
                    parsed = retry_parsed
                else:
                    llm_event["parse_retry_recovered"] = False
                    retry_event["parse_retry_success"] = False
                    parsed = retry_parsed
        except ReviewRunCancelled as exc:
            _emit_reasoning_progress(
                state,
                status="cancelled",
                label=batch_label,
                detail=str(exc)[:200],
                elapsed_s=time.monotonic() - batch_t0,
                node="run_reasoning_units.batch",
                unit_idx=unit_idx,
                total_units=total_units,
            )
            raise
        except Exception as exc:
            _emit_reasoning_progress(
                state,
                status="error",
                label=batch_label,
                detail=str(exc)[:200],
                elapsed_s=time.monotonic() - batch_t0,
                node="run_reasoning_units.batch",
                unit_idx=unit_idx,
                total_units=total_units,
            )
            raise
        if not parsed.get("parsed_ok", True):
            parsed_event["parse_ok"] = False
            if parsed.get("error_code"):
                parsed_event["error_code"] = parsed.get("error_code")
            if parsed.get("validation_error"):
                parsed_event["validation_error"] = parsed.get("validation_error")
            if parsed.get("parse_detail"):
                parsed_event["parse_detail"] = parsed.get("parse_detail")
        merged_results.extend(parsed.get("results") or [])
        merged_findings.extend(parsed.get("findings") or [])
        _emit_reasoning_progress(
            state,
            status="done",
            label=batch_label,
            detail=f"完成 {len(batch_cps)} 个质控点，返回 {len(parsed.get('results') or [])} 条结果",
            elapsed_s=time.monotonic() - batch_t0,
            node="run_reasoning_units.batch",
            unit_idx=unit_idx,
            total_units=total_units,
        )

    logger.info("  [%s] done: %d results, %d findings", unit_name[:10], len(merged_results), len(merged_findings))

    # Build checkpoint outcomes from ALL results (including pass/na)
    checkpoint_lookup_local = {str(cp.get("id", "")): cp for cp in all_cp}
    for r in merged_results:
        cp_id = str(r.get("id", ""))
        raw_result = str(r.get("result", "unknown"))
        cp_info = checkpoint_lookup_local.get(cp_id, {})
        result_source = str(r.get("source") or "llm")
        checkpoint_outcomes.append(emit_outcome(
            unit=unit, checkpoint=cp_info if cp_info else {"id": cp_id},
            raw_result=raw_result,
            status=map_raw_result_to_status(raw_result),
            source=result_source,
            confidence=float(r.get("confidence")) if isinstance(r.get("confidence"), (int, float)) else _default_platform_confidence(raw_result, str(cp_info.get("severity", ""))),
            rationale=str(r.get("reasoning", "")),
            recommendation=str(r.get("recommendation", "")),
            kb_query_hints=r.get("kb_query_hints") if isinstance(r.get("kb_query_hints"), list) else [],
            selected_section_ids=section_ids,
            selected_fact_paths=matched_fact_paths,
            missing_required_inputs=(
                [str(item) for item in r.get("missing_required_inputs") if str(item).strip()]
                if isinstance(r.get("missing_required_inputs"), list)
                else missing_required_facts
            ),
            batch_id=batch_id_map.get(cp_id) if result_source == "llm" else None,
        ))

    # Also emit error outcomes for parse-failed batches where no results came back
    result_cp_ids = {str(r.get("id", "")) for r in merged_results}
    for ev in unit_llm_events:
        if not ev.get("parse_ok", True):
            # Find checkpoints from this batch that have no results
            batch_cp_ids = ev.get("checkpoint_ids") or []
            for cpid in batch_cp_ids:
                if cpid and cpid not in result_cp_ids:
                    cp_info = checkpoint_lookup_local.get(cpid, {"id": cpid})
                    error_code = str(ev.get("error_code") or "").strip()
                    if error_code:
                        error_source = "llm_provider" if error_code.startswith("llm_provider_") or error_code == "llm_call_failed" else "parser"
                        raw_result = error_code
                    else:
                        error_source = "timeout" if "timeout" in str(ev.get("validation_error", "")).lower() else "parser"
                        raw_result = "timeout" if error_source == "timeout" else "parse_error"
                    checkpoint_outcomes.append(emit_outcome(
                        unit=unit, checkpoint=cp_info,
                        raw_result=raw_result,
                        status="error",
                        source=error_source,
                        rationale=str(ev.get("validation_error", "LLM response could not be parsed"))[:200],
                        selected_section_ids=section_ids,
                        selected_fact_paths=matched_fact_paths,
                        missing_required_inputs=missing_required_facts,
                        batch_id=ev.get("batch_id"),
                    ))

    failed_checkpoint_ids = {
        str(cpid)
        for ev in unit_llm_events
        if not ev.get("parse_ok", True)
        for cpid in (ev.get("checkpoint_ids") or [])
        if str(cpid).strip()
    }
    merged_parsed = {
        "parsed_ok": True,
        "results": merged_results,
        "findings": merged_findings,
        "failed_checkpoint_ids": sorted(failed_checkpoint_ids),
    }
    completion_unit = dict(unit, checkpoints=all_cp)
    unit_findings = _validate_completion(merged_parsed, completion_unit, review_type, unit_idx, state)

    # Completion policy outcomes for checkpoints missing from LLM response (and not already error)
    outcome_cp_ids = {str(o.get("checkpoint_id", "")) for o in checkpoint_outcomes}
    for cp in all_cp:
        cp_id = str(cp.get("id", ""))
        if cp_id and cp_id not in outcome_cp_ids:
            checkpoint_outcomes.append(emit_outcome(
                unit=unit, checkpoint=cp,
                raw_result="missing",
                status="insufficient",
                source="completion_policy",
                rationale="LLM 未返回该检查点的判定结果。",
                selected_section_ids=section_ids,
                selected_fact_paths=matched_fact_paths,
                missing_required_inputs=missing_required_facts,
            ))

    _emit_reasoning_progress(
        state,
        status="done",
        label=unit_label,
        detail=f"完成 {len(checkpoint_outcomes)} 个质控点，产生 {len(unit_findings)} 条问题",
        elapsed_s=time.monotonic() - unit_t0,
        node="run_reasoning_units.unit",
        unit_idx=unit_idx,
        total_units=total_units,
    )

    return unit_findings, checkpoint_outcomes, unit_llm_events


def _reconcile_expected_checkpoint_outcomes(
    *,
    units: list[dict[str, Any]],
    checkpoint_outcomes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Left-join runtime outcomes against the package checkpoint catalog.

    Unit-level completion only works after a unit starts. This final pass
    protects external rule_results from missing rows if a whole unit is skipped
    or fails before its local completion policy runs.
    """
    expected: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for unit in units:
        if not isinstance(unit, dict) or unit.get("unit_type", "review") != "review":
            continue
        for checkpoint in unit.get("checkpoints") or []:
            if not isinstance(checkpoint, dict):
                continue
            cp_id = str(checkpoint.get("id") or checkpoint.get("checkpoint_id") or "").strip()
            if cp_id:
                expected.setdefault(cp_id, (unit, checkpoint))

    seen = {
        str(outcome.get("checkpoint_id") or outcome.get("rule_code") or "").strip()
        for outcome in checkpoint_outcomes
        if isinstance(outcome, dict)
    }
    reconciled = list(checkpoint_outcomes)
    for cp_id, (unit, checkpoint) in expected.items():
        if cp_id in seen:
            continue
        outcome = emit_outcome(
            unit=unit,
            checkpoint=checkpoint,
            raw_result="missing",
            status="insufficient",
            source="completion_policy",
            rationale="运行完成后未获得该检查点判定结果，按完整性保护补齐为证据不足。",
        )
        outcome["completion_reconciled"] = True
        reconciled.append(outcome)
        seen.add(cp_id)
    return reconciled


def run_reasoning_units(state: GraphState) -> GraphState:
    """Execute reasoning_units from the platform workbench."""
    from app.core.config import get_settings

    settings = get_settings()
    skill_meta_bundle = state.get("skill_meta_bundle") or {}
    skill_authoring_bundle = state.get("skill_authoring_bundle") or {}
    document_sections_bundle = state.get("document_sections_bundle") or {}
    patient_facts = state.get("patient_facts") or {}
    clinical_facts = state.get("clinical_decision_facts") or {}
    review_types = state.get("review_types") or []

    all_findings: list[dict[str, Any]] = []
    all_checkpoint_outcomes: list[dict[str, Any]] = []
    all_unit_llm_events: list[dict[str, Any]] = []
    report_sections: list[dict[str, Any]] = []
    t0 = time.monotonic()
    executed_platform_review = False

    for review_type in review_types:
        meta = skill_meta_bundle.get(review_type) or {}
        if meta.get("reasoning_mode") != "platform_prompt":
            continue
        executed_platform_review = True
        review_outcome_start = len(all_checkpoint_outcomes)

        reasoning_schema = meta.get("reasoning_schema") or {}
        units = reasoning_schema.get("reasoning_units") or []
        formal_rules_by_checkpoint = _formal_rules_by_checkpoint(reasoning_schema)
        deterministic_hint_policy = resolve_deterministic_hint_policy(reasoning_schema)
        evidence_selection_policy = (
            reasoning_schema.get("evidence_selection_policy")
            if isinstance(reasoning_schema, dict)
            else None
        )
        log_deterministic_hint_policy_diagnostics(
            deterministic_hint_policy,
            context={
                "caller": "run_reasoning_units",
                "review_type": review_type,
                "unit_count": len(units),
                "unit_ids": [
                    str(unit.get("unit_id") or "")
                    for unit in units
                    if isinstance(unit, dict)
                ],
            },
        )
        hybrid_deterministic_first = bool(deterministic_hint_policy.get("enabled"))
        clinical_intent = meta.get("clinical_intent", "")
        logic_notes = meta.get("logic_notes", "")

        # Get section_files (with text) from document_sections_bundle
        doc_bundle = document_sections_bundle.get(review_type) or {}
        section_files = doc_bundle.get("section_files") or []

        # Build semantic_role lookup from section_schema
        authoring = skill_authoring_bundle.get(review_type) or {}
        section_schema = authoring.get("section_schema") or {}
        role_map = _build_section_type_to_roles(section_schema)

        def _execute_one_unit(unit_idx: int, unit: dict) -> tuple[list[dict], list[dict] | None, list[dict], list[dict]]:
            """Execute a single reasoning unit.

            Returns (findings, doc_output_or_None, checkpoint_outcomes, unit_llm_events).
            """
            unit_name = unit.get("unit_name", f"unit_{unit_idx}")
            unit_type = unit.get("unit_type", "review")

            if unit_type == "review":
                # Delegate to shared helper (also used by dry-run)
                unit_findings, checkpoint_outcomes, unit_llm_events = execute_review_unit_standalone(
                    unit=unit, unit_idx=unit_idx,
                    section_files=section_files, role_map=role_map,
                    patient_facts=patient_facts, clinical_facts=clinical_facts,
                    clinical_intent=clinical_intent, logic_notes=logic_notes,
                    review_type=review_type, state=state, settings=settings,
                    total_units=len(units),
                    hybrid_deterministic_first=hybrid_deterministic_first,
                    deterministic_hint_policy=deterministic_hint_policy,
                    formal_rules_by_checkpoint=formal_rules_by_checkpoint,
                    evidence_selection_policy=evidence_selection_policy,
                )

                # Note: High-severity pass gate for non-platform units is not applicable
                # here — execute_review_unit_standalone only handles platform units.
                # Legacy non-platform pass gates remain in run_skill_reasoning.

                return unit_findings, None, checkpoint_outcomes, unit_llm_events
            else:
                # Summary/education units — compute section/fact data locally
                # Summary/education units don't gate on missing required roles —
                # they're generative and best-effort on whatever sections exist.
                unit_label = _unit_progress_label(unit_idx, len(units), str(unit_name))
                unit_t0 = time.monotonic()
                _emit_reasoning_progress(
                    state,
                    status="start",
                    label=unit_label,
                    detail="开始生成文档型质控产物",
                    node="run_reasoning_units.unit",
                    unit_idx=unit_idx,
                    total_units=len(units),
                )
                _sec_texts, _sec_ids, _ = _select_sections(unit, section_files, role_map)
                _fact_data, _, _ = _select_facts(unit, patient_facts, clinical_facts)
                _fact_pack = _build_unit_fact_pack(unit, patient_facts, clinical_facts, state)
                unit_llm_events_local: list[dict] = []
                prompt = _assemble_prompt(
                    unit=unit, clinical_intent=clinical_intent, logic_notes=logic_notes,
                    section_texts=_sec_texts, fact_data=_fact_data, unit_fact_pack=_fact_pack,
                )
                _raise_if_cancel_requested(state)
                try:
                    llm_response, llm_event = _call_llm(
                        prompt,
                        unit,
                        settings,
                        source_context={
                            "source_kind": "review_run",
                            "source_id": str(state.get("run_id") or "unknown"),
                            "run_id": state.get("run_id"),
                            "config_version": state.get("llm_config_version"),
                            "facts_contract_id": state.get("facts_contract_id"),
                            "catalog_hash": state.get("catalog_hash"),
                            "review_type": review_type,
                            "capability_type": state.get("current_capability_type"),
                        },
                    )
                except ReviewRunCancelled as exc:
                    _emit_reasoning_progress(
                        state,
                        status="cancelled",
                        label=unit_label,
                        detail=str(exc)[:200],
                        elapsed_s=time.monotonic() - unit_t0,
                        node="run_reasoning_units.unit",
                        unit_idx=unit_idx,
                        total_units=len(units),
                    )
                    raise
                except Exception as exc:
                    _emit_reasoning_progress(
                        state,
                        status="error",
                        label=unit_label,
                        detail=str(exc)[:200],
                        elapsed_s=time.monotonic() - unit_t0,
                        node="run_reasoning_units.unit",
                        unit_idx=unit_idx,
                        total_units=len(units),
                    )
                    raise
                unit_llm_events_local.append(llm_event)
                doc_output = _parse_document_response(
                    llm_response,
                    unit,
                    review_type,
                    unit_idx,
                    state=state,
                    model_name=str(llm_event.get("model_name") or ""),
                )
                if doc_output is None:
                    llm_event["parse_ok"] = False
                    llm_event["error_code"] = "llm_output_parse_failed"
                    llm_event["validation_error"] = "document_response_parse_failed"
                if doc_output:
                    doc_output = _validate_document_completion(doc_output, unit, state)
                _emit_reasoning_progress(
                    state,
                    status="done",
                    label=unit_label,
                    detail="文档型质控产物已生成" if doc_output else "未生成文档型质控产物",
                    elapsed_s=time.monotonic() - unit_t0,
                    node="run_reasoning_units.unit",
                    unit_idx=unit_idx,
                    total_units=len(units),
                )
                return [], doc_output, [], unit_llm_events_local

        max_parallel = _resolve_reasoning_max_parallel(reasoning_schema, state, review_type)
        if max_parallel > 1:
            logger.info("Executing %d units in parallel (max %d)", len(units), max_parallel)
            with ThreadPoolExecutor(max_workers=max_parallel) as executor:
                futures = {
                    executor.submit(_execute_one_unit, idx, unit): idx
                    for idx, unit in enumerate(units)
                }
                for future in as_completed(futures):
                    idx = futures[future]
                    try:
                        unit_findings, doc_output, outcomes, events = future.result()
                        all_findings.extend(unit_findings)
                        all_checkpoint_outcomes.extend(outcomes)
                        all_unit_llm_events.extend(events)
                        if doc_output:
                            report_sections.append(doc_output)
                    except ReviewRunCancelled:
                        raise
                    except Exception as exc:
                        logger.error("Unit %d execution failed: %s", idx, exc)
                        _failed_unit = units[idx] if idx < len(units) else {}
                        _emit_reasoning_progress(
                            state,
                            status="error",
                            label=_unit_progress_label(idx, len(units), str(_failed_unit.get("unit_name", idx))),
                            detail=str(exc)[:200],
                            node="run_reasoning_units.unit",
                            unit_idx=idx,
                            total_units=len(units),
                        )
                        error_code = str(getattr(exc, "code", "") or "reasoning_unit_execution_failed")
                        _record_unit_failure_diagnostic(
                            _failed_unit,
                            review_type,
                            idx,
                            str(exc),
                            state,
                            code=error_code,
                        )
                        # Emit error outcomes for all checkpoints in failed unit
                        for cp in (_failed_unit.get("checkpoints") or []):
                            source = "llm_provider" if error_code.startswith("llm_provider_") or error_code == "llm_call_failed" else "exception"
                            all_checkpoint_outcomes.append(emit_outcome(
                                unit=_failed_unit, checkpoint=cp,
                                raw_result=error_code if source == "llm_provider" else "exception",
                                status="error",
                                source=source,
                                rationale=str(exc)[:200],
                            ))
                        state.setdefault("warnings", []).append({
                            "node": "run_reasoning_units",
                            "message": f"unit {_failed_unit.get('unit_name', idx)} execution failed: {exc}",
                        })
        else:
            for idx, unit in enumerate(units):
                try:
                    unit_findings, doc_output, outcomes, events = _execute_one_unit(idx, unit)
                    all_findings.extend(unit_findings)
                    all_checkpoint_outcomes.extend(outcomes)
                    all_unit_llm_events.extend(events)
                    if doc_output:
                        report_sections.append(doc_output)
                except ReviewRunCancelled:
                    raise
                except Exception as exc:
                    logger.error("Unit %d execution failed: %s", idx, exc)
                    _emit_reasoning_progress(
                        state,
                        status="error",
                        label=_unit_progress_label(idx, len(units), str(unit.get("unit_name", idx))),
                        detail=str(exc)[:200],
                        node="run_reasoning_units.unit",
                        unit_idx=idx,
                        total_units=len(units),
                    )
                    error_code = str(getattr(exc, "code", "") or "reasoning_unit_execution_failed")
                    _record_unit_failure_diagnostic(
                        unit,
                        review_type,
                        idx,
                        str(exc),
                        state,
                        code=error_code,
                    )
                    for cp in (unit.get("checkpoints") or []):
                        source = "llm_provider" if error_code.startswith("llm_provider_") or error_code == "llm_call_failed" else "exception"
                        all_checkpoint_outcomes.append(emit_outcome(
                            unit=unit, checkpoint=cp,
                            raw_result=error_code if source == "llm_provider" else "exception",
                            status="error",
                            source=source,
                            rationale=str(exc)[:200],
                        ))
                    state.setdefault("warnings", []).append({
                        "node": "run_reasoning_units",
                        "message": f"unit {unit.get('unit_name', idx)} execution failed: {exc}",
                    })

        review_outcomes = all_checkpoint_outcomes[review_outcome_start:]
        reconciled_outcomes = _reconcile_expected_checkpoint_outcomes(
            units=units,
            checkpoint_outcomes=review_outcomes,
        )
        if len(reconciled_outcomes) != len(review_outcomes):
            all_checkpoint_outcomes[review_outcome_start:] = reconciled_outcomes
            logger.info(
                "Reconciled %d missing checkpoint outcomes for review_type=%s",
                len(reconciled_outcomes) - len(review_outcomes),
                review_type,
            )

    duration_ms = int((time.monotonic() - t0) * 1000)
    logger.info("Platform reasoning completed: %d findings, %d report sections in %dms",
                len(all_findings), len(report_sections), duration_ms)

    if executed_platform_review:
        state["platform_reasoning_executed"] = True

    if all_findings:
        existing = state.get("findings") or []
        state["findings"] = existing + all_findings

    if report_sections:
        existing = state.get("platform_document_outputs") or []
        state["platform_document_outputs"] = existing + report_sections

    # Phase A: persist observation layer
    if all_checkpoint_outcomes:
        state["unit_outcomes"] = all_checkpoint_outcomes
        state["outcome_summary"] = build_outcome_summary(all_checkpoint_outcomes)
    if all_unit_llm_events:
        existing_events = state.get("llm_events") or []
        state["llm_events"] = existing_events + all_unit_llm_events

    return state


def _build_section_type_to_roles(section_schema: dict) -> dict[str, list[str]]:
    """Build mapping from section_type to semantic_roles using section_schema."""
    mapping: dict[str, list[str]] = {}
    for sec in section_schema.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        sec_type = str(sec.get("section_type") or "")
        roles = sec.get("semantic_roles") or []
        if sec_type and roles:
            mapping[sec_type] = [str(r) for r in roles]
    return mapping


def _select_sections(
    unit: dict,
    section_files: list[dict],
    role_map: dict[str, list[str]],
) -> tuple[str, list[str], list[dict]]:
    """Select document section texts matching unit's section_selectors.

    Each per-role selector with `required: true` is treated as an independent
    must-have input (role-wise AND, Phase E). If no available section covers a
    required role, it is reported in the third element of the return so the
    caller can surface an `insufficient` outcome with both `semantic_role`
    and the blueprint author's original `display_name`.

    Returns:
        (concatenated_text, section_ids, missing_required_roles)
        where missing_required_roles is a list of
        ``{"semantic_role": str, "display_name": str}`` dicts — empty when all
        required roles were covered.
    """
    selectors = unit.get("section_selectors") or []
    wanted_roles: set[str] = set()
    wanted_types: set[str] = set()
    # Track each required selector so we can report per-role misses back up.
    required_descriptors: list[tuple[str, str]] = []  # (role, display_name)

    for sel in selectors:
        if not isinstance(sel, dict):
            continue
        by = sel.get("by", "")
        values = sel.get("values") or []
        if by == "semantic_role":
            wanted_roles.update(str(v) for v in values)
            if sel.get("required"):
                display = str(sel.get("display_name") or (values[0] if values else ""))
                for v in values:
                    required_descriptors.append((str(v), display))
        elif by == "section_type":
            wanted_types.update(str(v) for v in values)

    # Which section_types satisfy each required role? Compute once.
    role_to_types: dict[str, set[str]] = {}
    if wanted_roles:
        for sec_type, roles in role_map.items():
            for r in roles:
                if r in wanted_roles:
                    role_to_types.setdefault(r, set()).add(sec_type)
                    wanted_types.add(sec_type)

    present_types: set[str] = {
        str(sec.get("section_type") or "")
        for sec in section_files
        if str(sec.get("text") or "").strip()
    }

    missing_required_roles: list[dict] = []
    seen_missing: set[str] = set()
    for role, display in required_descriptors:
        if role in seen_missing:
            continue
        candidate_types = role_to_types.get(role, set())
        if not candidate_types or not (candidate_types & present_types):
            missing_required_roles.append({
                "semantic_role": role,
                "display_name": display,
            })
            seen_missing.add(role)

    if not wanted_types:
        # No selectors — use all sections (truncated)
        parts = []
        ids = []
        total = 0
        for idx, sec in enumerate(section_files):
            text = str(sec.get("text") or "")
            if not text:
                continue
            if total + len(text) > _MAX_SECTION_CHARS_PER_UNIT:
                break
            sec_type = sec.get("section_type") or sec.get("instance_name") or ""
            parts.append(f"【{sec_type}】\n{text}")
            ids.append(f"{sec_type}#{idx}")
            total += len(text)
        return "\n\n".join(parts), ids, missing_required_roles

    matched_texts: list[str] = []
    matched_ids: list[str] = []
    total_chars = 0
    for idx, sec in enumerate(section_files):
        sec_type = str(sec.get("section_type") or "")
        text = str(sec.get("text") or "")
        if not text:
            continue

        if sec_type in wanted_types:
            if total_chars + len(text) > _MAX_SECTION_CHARS_PER_UNIT:
                remaining = _MAX_SECTION_CHARS_PER_UNIT - total_chars
                if remaining > 200:
                    instance = sec.get("instance_name") or sec_type
                    matched_texts.append(f"【{instance}（截断）】\n{text[:remaining]}")
                    matched_ids.append(f"{sec_type}#{idx}")
                break
            instance = sec.get("instance_name") or sec_type
            matched_texts.append(f"【{instance}】\n{text}")
            matched_ids.append(f"{sec_type}#{idx}")
            total_chars += len(text)

    return "\n\n".join(matched_texts), matched_ids, missing_required_roles


def _select_facts(unit: dict, patient_facts: dict, clinical_facts: dict) -> tuple[str, list[str], list[str]]:
    """Select facts matching unit's fact_selectors.

    Returns (fact_text, matched_paths, missing_required_paths).
    """
    selectors = unit.get("fact_selectors") or []
    if not selectors:
        parts = []
        matched = []
        for key in ("diagnoses", "medications", "allergies"):
            val = patient_facts.get(key)
            if val:
                parts.append(f"{key}: {json.dumps(val, ensure_ascii=False)[:500]}")
                matched.append(key)
        return "\n".join(parts), matched, []

    parts = []
    matched_paths: list[str] = []
    missing_required: list[str] = []
    for sel in selectors:
        if not isinstance(sel, dict):
            continue
        path = str(sel.get("path", ""))
        alias = str(sel.get("alias", path))
        required = bool(sel.get("required", False))
        segments = path.split(".")
        source = patient_facts if segments[0] == "patient_facts" else clinical_facts
        value = source
        for seg in segments[1:]:
            if isinstance(value, dict):
                value = value.get(seg)
            else:
                value = None
                break
        if value is not None:
            text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
            parts.append(f"{alias}: {text[:500]}")
            matched_paths.append(alias)
        elif required:
            missing_required.append(alias)

    return "\n".join(parts), matched_paths, missing_required


def _extract_label_from_reasoning(reasoning: str) -> str:
    """Extract inline label from reasoning.

    Supports the platform's 5-value label set:
    issue / needs_plan / pass / insufficient / na
    """
    import re
    match = re.search(
        r"结论[：:]\s*\[(issue|needs_plan|pass|insufficient|na)\]",
        reasoning,
        re.IGNORECASE,
    )
    if match:
        label = match.group(1).lower()
        if label == "issue":
            return "fail"
        if label == "needs_plan":
            return "needs_plan"
        if label == "insufficient":
            return "insufficient_info"
        return label  # pass or na
    return ""


def _keyword_fallback(reasoning: str) -> str:
    """Last-resort: extract result from reasoning keywords."""
    _na_kw = ("不适用", "不涉及", "非本患者")
    _fail_kw = ("不合理", "存在问题", "未给予", "未进行",
                "未启动", "未调整", "漏诊", "漏治", "已停用", "未开具",
                "未包含", "中断", "不足",
                "不规范", "不充分", "存在风险", "存在缺陷", "发现问题")
    _insuf_kw = ("信息不足", "无法判定", "未找到相关信息", "病历中未提及", "完全没有",
                 "未评估", "未记录", "缺失", "未明确", "未体现",
                 "无法确认", "无法判断", "未提及")
    _pass_kw = ("符合指南", "合理", "未发现问题", "符合要求")
    if any(kw in reasoning for kw in _na_kw):
        return "na"
    # Check insufficient BEFORE fail — conservative bias reduces boundary fluctuation
    if any(kw in reasoning for kw in _insuf_kw):
        return "insufficient_info"
    if any(kw in reasoning for kw in _fail_kw):
        return "fail"
    if any(kw in reasoning[:150] for kw in _pass_kw):
        return "pass"
    return "insufficient_info"


def _build_unit_fact_pack(unit: dict, patient_facts: dict, clinical_facts: dict, state: dict) -> str:
    """Build a stable, structured fact pack for this unit.

    This combines:
    1. Core timeline facts (medication_timeline, medication_changes, adverse_events)
    2. Derived views (if available)
    3. Key patient facts selected by unit's fact_selectors

    The fact pack is shared across all batches within this unit,
    ensuring consistent context for checkpoint evaluation.
    """
    parts: list[str] = []

    # Medication timeline
    timeline = patient_facts.get("medication_timeline") or []
    if timeline:
        tl_lines = []
        for entry in timeline:
            line = f"- {entry.get('time', '?')} {entry.get('drug_name', '?')}: {entry.get('action', '?')}"
            if entry.get("dose"):
                line += f" ({entry['dose']})"
            if entry.get("reason"):
                line += f" 原因：{entry['reason']}"
            tl_lines.append(line)
        parts.append("### 用药时间线\n" + "\n".join(tl_lines))

    # Medication changes
    changes = patient_facts.get("medication_changes") or []
    if changes:
        ch_lines = []
        for mc in changes:
            if isinstance(mc, dict):
                line = f"- {mc.get('time', '?')} {mc.get('drug_name', '?')} → {mc.get('change_type', '?')}"
                if mc.get("reason"):
                    line += f"（{mc['reason']}）"
                if mc.get("source_quote"):
                    line += f" 「{mc['source_quote'][:50]}」"
                ch_lines.append(line)
        if ch_lines:
            parts.append("### 用药变更事件\n" + "\n".join(ch_lines))

    # Adverse events
    ae = patient_facts.get("adverse_events") or []
    if ae:
        ae_lines = []
        for event in ae:
            if isinstance(event, dict):
                line = f"- {event.get('time', '?')} {event.get('event', '?')}"
                if event.get("related_drug"):
                    line += f"（相关药物：{event['related_drug']}）"
                if event.get("action_taken"):
                    line += f" → {event['action_taken']}"
                ae_lines.append(line)
        if ae_lines:
            parts.append("### 不良事件\n" + "\n".join(ae_lines))

    # Discharge medications
    discharge_meds = patient_facts.get("discharge_medications") or []
    if discharge_meds:
        dm_lines = [f"- {m.get('name', '?')} {m.get('dose', '')} {m.get('frequency', '')}" for m in discharge_meds if isinstance(m, dict)]
        if dm_lines:
            parts.append("### 出院带药\n" + "\n".join(dm_lines))

    # Followup plan
    fp = patient_facts.get("followup_plan")
    if fp:
        parts.append(f"### 随访计划\n{fp}")

    # Core diagnoses
    diagnoses = patient_facts.get("diagnoses") or []
    if diagnoses:
        parts.append("### 诊断\n" + "、".join(str(d) for d in diagnoses[:10]))

    # Derived views (if available in state)
    derived = state.get("derived_views") or {}
    for view_key in ("medication_timeline_draft", "risk_event_draft", "clinical_phase_draft"):
        view = derived.get(view_key)
        if view and isinstance(view, str) and len(view) > 10:
            parts.append(f"### {view_key}\n{view[:600]}")
        elif view and isinstance(view, dict):
            parts.append(f"### {view_key}\n{json.dumps(view, ensure_ascii=False)[:600]}")

    return "\n\n".join(parts) if parts else ""


def _format_json_stability_contract(raw: Any) -> str:
    """Render optional per-unit JSON stability instructions."""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    if not isinstance(raw, dict):
        return ""

    lines: list[str] = []
    reason = str(raw.get("observed_failure_mode") or "").strip()
    if reason:
        lines.append(f"触发原因：{reason}")

    instructions = raw.get("instructions")
    if isinstance(instructions, list):
        for item in instructions:
            text = str(item or "").strip()
            if text:
                lines.append(f"- {text}")
    else:
        text = str(instructions or "").strip()
        if text:
            lines.append(text)

    limits: list[str] = []
    for key, label in (
        ("max_reasoning_chars", "reasoning 最大字数"),
        ("max_recommendation_chars", "recommendation 最大字数"),
        ("max_quote_chars", "单条病历摘录最大字数"),
        ("max_kb_query_hints", "kb_query_hints 最大数量"),
    ):
        value = raw.get(key)
        if value is not None and str(value).strip():
            limits.append(f"{label}: {value}")
    if limits:
        lines.append("- " + "；".join(limits))
    return "\n".join(lines).strip()


def _assemble_prompt(
    *,
    unit: dict,
    clinical_intent: str,
    logic_notes: str,
    section_texts: str,
    fact_data: str,
    unit_fact_pack: str = "",
    selected_evidence_text: str = "",
) -> str:
    """Assemble the complete LLM prompt for one reasoning unit."""
    unit_type = unit.get("unit_type", "review")
    system_template = unit.get("system_template") or ""
    task_template = unit.get("task_template") or ""
    policy_notes = unit.get("policy_notes") or ""
    checkpoints = unit.get("checkpoints") or []
    completion_policy = unit.get("completion_policy") or {}
    require_chart_quote = bool(completion_policy.get("all_checkpoints_required"))

    parts: list[str] = []

    if system_template:
        parts.append(f"## 角色\n{system_template}")
    else:
        parts.append("## 角色\n你是一名资深临床药师，基于病历资料和参考文献进行专业的临床药学评价。")

    if clinical_intent:
        parts.append(f"## 技能目标\n{clinical_intent}")

    if task_template:
        parts.append(f"## 本次任务\n{task_template}")

    if policy_notes:
        parts.append(f"## 补充规则\n{policy_notes}")

    if unit_type == "review" and checkpoints:
        cp_lines = []
        for cp in checkpoints:
            severity = cp.get("severity", "")
            cp_lines.append(f"- {cp.get('id', '')} [{severity}] {cp.get('check', '')}")
        parts.append(f"## 检查点（必须逐项回答）\n" + "\n".join(cp_lines))

    # Three-section input: stable facts → patient info → case text
    if unit_fact_pack:
        parts.append(f"## 已提取的稳定事实（优先参考）\n{unit_fact_pack}")

    if fact_data:
        parts.append(f"## 患者基本信息\n{fact_data}")

    if selected_evidence_text:
        parts.append(f"## 精选病历证据（用于本批次优先核对）\n{selected_evidence_text}")

    if section_texts:
        parts.append(f"## 病历原文（用于补充验证）\n{section_texts}")

    # Output format — analysis + inline label
    if unit_type == "review":
        parts.append(
            "## 输出要求\n"
            '返回 JSON 对象 {"results": [...]}\n'
            "results 数组中每项包含：\n"
            '- "id": 检查点编号（必须与上方检查点列表中的编号完全一致）\n'
            '- "reasoning": 分析内容，格式须为：\n'
            "  结论：[标签] 一句话结论\n"
            "  人话解释：通俗解释原因\n"
            "  判定依据：病历事实与指南/规范的对照分析\n"
            "  病历具体情况：相关的病历原文摘录（尽量完整引用）\n"
            '- "recommendation": 如果存在问题，给出处理建议（不超过100字），无问题写空字符串\n'
            '- "severity": 严重程度\n'
            '- "kb_query_hints": 用于检索指南的关键词（1-3个短语）\n\n'
            "## 标签规则（必须严格遵守）\n"
            "结论行必须以方括号标签开头，只能是以下四种之一：\n"
            "- [issue] — 病历中有足够信息，且可以确定存在问题（如剂量明确但不达标、治疗方案与指南矛盾、病历明确记录了未执行某操作）\n"
            "- [pass] — 病历中有足够信息，且可以确认符合指南要求\n"
            "- [insufficient] — 病历中缺少做出判定所需的关键信息，无法确定是否存在问题\n"
            "- [na] — 该检查点明确不适用于本患者（如患者无该诊断或该临床情况）\n\n"
            "## 边界判定准则（优先于标签规则的细则）\n"
            "1. 「病历未提及某项评估或治疗」≠「确认未执行」→ 标 [insufficient]，不得标 [issue]\n"
            "2. 「有药物名称但缺少剂量/频次/疗程」→ 无法判定合理性 → 标 [insufficient]\n"
            "3. 「病历有部分信息但关键判定数据缺失」→ 标 [insufficient]\n"
            "4. 只有病历中存在明确的、可引用的事实依据时，才可标 [issue] 或 [pass]\n"
            "5. 当犹豫 [issue] 还是 [insufficient] 时 → 选 [insufficient]\n\n"
            "示例：\n"
            "  结论：[issue] 病历记录瑞舒伐他汀10mg/日，属中等强度他汀，未达到卒中二级预防的强化标准\n"
            "  结论：[insufficient] 医嘱中有瑞舒伐他汀但未记录具体剂量，无法判断是否达到强化标准\n"
            "  结论：[insufficient] 病历中未找到抑郁筛查相关记录，无法判定是否进行了评估\n"
            "  结论：[pass] 双联抗血小板方案（阿司匹林+氯吡格雷）使用21天后序贯单抗，符合指南\n"
            "  结论：[na] 患者非房颤，抗凝检查点不适用\n\n"
            "## JSON 硬约束\n"
            "- 顶层必须且只能是一个 JSON 对象，不得输出数组、Markdown、代码块、解释文字或第二个 JSON 对象\n"
            '- 顶层对象必须形如 {"results":[...]}，results 必须覆盖本批次每一个检查点 id，且不得新增其他 id\n'
            '- 每个 result 只能使用这些键："id", "result", "reasoning", "recommendation", "severity", "kb_query_hints"\n'
            '- "result" 只能是 "issue", "pass", "insufficient", "na" 之一\n'
            "- 字符串内部如需引用病历原文，只保留最短必要短句，并正确转义引号和换行\n"
            "- 输出前自检：必须能被 json.loads 直接解析\n\n"
            "- 不得编造病历中不存在的信息\n"
            "- 不得将「未提及」等同于「确认缺失」\n"
            "- 只返回 JSON"
        )
    elif unit_type == "summary":
        summary_requirement = (
            '返回 JSON 对象 {"title": "...", "sections": [...], "summary": "..."}\n'
            "sections 数组中每项有 heading 和 content。"
        )
        if require_chart_quote:
            summary_requirement += '\nsections 每项还必须包含 "evidence_quote"，填写对应的病历原文短句。'
        parts.append(
            "## 输出要求\n"
            f"{summary_requirement}\n"
            "内容必须基于病历实际记录。只返回 JSON。"
        )
    else:
        education_requirement = (
            '返回 JSON 对象 {"title": "...", "body": "...", "key_points": [...], "safety_warnings": [...]}'
        )
        if require_chart_quote:
            education_requirement = (
                '返回 JSON 对象 {"title": "...", "body": "...", "key_points": [...], '
                '"safety_warnings": [...], "source_quotes": [...]}'
            )
        parts.append(
            "## 输出要求\n"
            f"{education_requirement}\n"
            "语言通俗易懂。只返回 JSON。"
        )

    json_stability_contract = _format_json_stability_contract(unit.get("json_stability_contract"))
    if json_stability_contract:
        parts.append(
            "## 本单元 JSON 稳定性约束（优先于上方默认输出要求）\n"
            f"{json_stability_contract}\n"
            "- 如果本节约束与上方默认输出要求冲突，以本节更短、更保守的要求为准。"
        )

    return "\n\n".join(parts)


def _call_llm(
    prompt: str,
    unit: dict,
    settings: Any,
    *,
    source_context: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Call LLM with assembled prompt. Returns (raw_response_text, llm_event_dict)."""
    import hashlib

    checkpoint_ids = [str(cp.get("id", "")) for cp in (unit.get("checkpoints") or [])]
    batch_id = str(unit.get("_batch_id", ""))
    unit_id = str(unit.get("unit_id", ""))
    source_context = dict(source_context or {})
    source_context.setdefault("unit_id", unit_id)
    source_context.setdefault("unit_name", str(unit.get("unit_name") or ""))
    if batch_id:
        source_context.setdefault("batch_id", batch_id)
    if checkpoint_ids:
        source_context.setdefault("checkpoint_ids", checkpoint_ids)
    audit_sink = "llm_call_audit+trace.llm_events" if _is_chart_qc_audit_context(source_context) else "trace.llm_events"

    # Template hash (unit config only, stable across cases)
    template_payload = json.dumps({
        "task_template": unit.get("task_template", ""),
        "policy_notes": unit.get("policy_notes", ""),
        "checkpoints": unit.get("checkpoints", []),
    }, sort_keys=True, ensure_ascii=False)
    template_hash = hashlib.sha256(template_payload.encode()).hexdigest()[:16]

    if not settings.llm_enabled or settings.llm_mock_mode:
        checkpoints = unit.get("checkpoints") or []
        policy = unit.get("completion_policy") or {}
        require_chart_quote = bool(policy.get("all_checkpoints_required"))
        if checkpoints:
            mock_results = [
                {"id": cp.get("id", ""), "has_relevant_chart_info": True, "issue_detected": False, "not_applicable": False,
                 "chart_quote": "mock", "reasoning": "结论：mock模式\n人话解释：mock模式", "recommendation": "", "severity": cp.get("severity", "")}
                for cp in checkpoints
            ]
            content = json.dumps({"results": mock_results}, ensure_ascii=False)
        elif unit.get("unit_type") == "education":
            mock_doc: dict[str, Any] = {
                "title": "Mock",
                "body": "mock模式",
                "key_points": ["按时服药"],
                "safety_warnings": ["注意观察不良反应"],
            }
            if require_chart_quote:
                mock_doc["source_quotes"] = ["病历原文示例"]
            content = json.dumps(mock_doc, ensure_ascii=False)
        else:
            mock_sections = [{"heading": "用药概况", "content": "mock模式"}]
            if require_chart_quote:
                mock_sections[0]["evidence_quote"] = "病历原文示例"
            content = json.dumps({"title": "Mock", "sections": mock_sections, "summary": "mock模式"}, ensure_ascii=False)
        event = {
            "task": "run_reasoning_units", "unit_id": unit_id,
            "checkpoint_ids": checkpoint_ids, "batch_id": batch_id,
            "model_name": "mock", "latency_ms": 0,
            "prompt_chars": len(prompt), "response_chars": len(content),
            "template_hash": template_hash,
            "rendered_prompt_hash": hashlib.sha256(prompt.encode()).hexdigest()[:16],
            "parse_ok": True, "validation_error": None,
            "audit_sink": "trace.llm_events",
        }
        return content, event

    if not settings.llm_api_key and getattr(settings, "model_registry_enabled", "false") != "true":
        checkpoints = unit.get("checkpoints") or []
        policy = unit.get("completion_policy") or {}
        require_chart_quote = bool(policy.get("all_checkpoints_required"))
        if checkpoints:
            mock_results = [
                {"id": cp.get("id", ""), "has_relevant_chart_info": True, "issue_detected": False, "not_applicable": False,
                 "chart_quote": "mock", "reasoning": "结论：mock模式\n人话解释：mock模式", "recommendation": "", "severity": cp.get("severity", "")}
                for cp in checkpoints
            ]
            content = json.dumps({"results": mock_results}, ensure_ascii=False)
        elif unit.get("unit_type") == "education":
            mock_doc: dict[str, Any] = {
                "title": "Mock",
                "body": "mock模式",
                "key_points": ["按时服药"],
                "safety_warnings": ["注意观察不良反应"],
            }
            if require_chart_quote:
                mock_doc["source_quotes"] = ["病历原文示例"]
            content = json.dumps(mock_doc, ensure_ascii=False)
        else:
            mock_sections = [{"heading": "用药概况", "content": "mock模式"}]
            if require_chart_quote:
                mock_sections[0]["evidence_quote"] = "病历原文示例"
            content = json.dumps({"title": "Mock", "sections": mock_sections, "summary": "mock模式"}, ensure_ascii=False)
        event = {
            "task": "run_reasoning_units", "unit_id": unit_id,
            "checkpoint_ids": checkpoint_ids, "batch_id": batch_id,
            "model_name": "mock", "latency_ms": 0,
            "prompt_chars": len(prompt), "response_chars": len(content),
            "template_hash": template_hash,
            "rendered_prompt_hash": hashlib.sha256(prompt.encode()).hexdigest()[:16],
            "parse_ok": True, "validation_error": None,
            "audit_sink": "trace.llm_events",
        }
        return content, event

    from app.llm.registry_runtime import post_chat_completion

    task_model = resolve_task_model("run_reasoning_units", settings=settings)
    t0 = time.monotonic()
    parse_ok = True
    validation_error = None
    error_code = None
    content = ""
    try:
        response_json = post_chat_completion(
            task_name="run_reasoning_units",
            model_override=task_model,
            source_context=source_context,
            messages=[
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            max_tokens=4000,
            response_format={"type": "json_object"},
            timeout=float(getattr(settings, "llm_timeout_seconds", 90) or 90),
        )
        content = response_json["choices"][0]["message"]["content"]
        content = content.strip()
    except Exception as exc:
        is_timeout = _is_timeout_exception(exc)
        if is_timeout:
            error_code = "llm_call_timeout"
        else:
            error_code = getattr(exc, "code", None) or "llm_call_failed"
        if getattr(settings, "model_registry_enabled", "false") == "true" and (source_context or {}).get("source_kind") in {"review_run", "qc_run"}:
            if is_timeout:
                raise ReasoningUnitLLMTimeout(str(exc)[:200]) from exc
            raise
        logger.error("Platform reasoning LLM call failed for unit '%s': %s",
                     unit.get("unit_name", ""), exc)
        content = json.dumps({"_error": str(exc)[:200], "_error_code": error_code}, ensure_ascii=False)
        parse_ok = False
        validation_error = str(exc)[:200]

    latency_ms = int((time.monotonic() - t0) * 1000)
    event = {
        "task": "run_reasoning_units", "unit_id": unit_id,
        "checkpoint_ids": checkpoint_ids, "batch_id": batch_id,
        "model_name": task_model, "latency_ms": latency_ms,
        "prompt_chars": len(prompt), "response_chars": len(content),
        "template_hash": template_hash,
        "rendered_prompt_hash": hashlib.sha256(prompt.encode()).hexdigest()[:16],
        "parse_ok": parse_ok, "validation_error": validation_error,
        "audit_sink": audit_sink,
    }
    if error_code:
        event["error_code"] = error_code
    return content, event


def _build_normalized_result(
    *,
    cp_id: str,
    result: str,
    reasoning: str,
    recommendation: str,
    severity: str,
    source: str,
    confidence: float | None = None,
    kb_query_hints: list[str] | None = None,
    missing_required_inputs: list[str] | None = None,
) -> dict[str, Any]:
    result_dict = {
        "id": cp_id,
        "result": result,
        "reasoning": reasoning,
        "recommendation": recommendation,
        "severity": severity,
        "source": source,
        "confidence": confidence,
        "kb_query_hints": list(kb_query_hints or []),
    }
    if missing_required_inputs:
        result_dict["missing_required_inputs"] = [
            str(item).strip()
            for item in missing_required_inputs
            if str(item).strip()
        ][:20]
    return result_dict


def _parse_review_response(
    raw: str,
    unit: dict,
    review_type: str,
    unit_idx: int,
    checkpoints: list[dict] | None = None,
    *,
    selected_section_ids: list[str] | None = None,
    qc_verifier_context: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
    model_name: str = "",
    record_diagnostic: bool = True,
) -> dict[str, Any]:
    """Parse LLM response into normalized review results and emitted findings."""
    unit_name = unit.get("unit_name", "")
    unit_id = str(unit.get("unit_id") or unit.get("id") or unit_name or "")
    checkpoint_lookup = {
        str(cp.get("id") or "").strip(): cp
        for cp in (checkpoints or [])
        if str(cp.get("id") or "").strip()
    }

    parsed_json = parse_chart_qc_json_output(raw)
    if not parsed_json.ok:
        logger.warning("Failed to parse LLM response for unit '%s'", unit_name)
        detail = {
            "task": "run_reasoning_units",
            "unit_id": unit_id,
            "model_name": model_name,
            **parsed_json.diagnostic_detail(),
        }
        if record_diagnostic:
            _record_runtime_diagnostic(
                state,
                code=parsed_json.error_code or "llm_output_parse_failed",
                message=f"模型输出无法解析，未完成检查单元：{unit_name}",
                unit_name=str(unit_name),
                unit_idx=unit_idx,
                review_type=review_type,
                detail=detail,
            )
        return {
            "parsed_ok": False,
            "results": [],
            "findings": [],
            "error_code": parsed_json.error_code or "llm_output_parse_failed",
            "validation_error": parsed_json.error_message or "JSON parse failed",
            "parse_detail": detail,
        }
    if parsed_json.object_count != 1:
        detail = {
            "task": "run_reasoning_units",
            "unit_id": unit_id,
            "model_name": model_name,
            **parsed_json.diagnostic_detail(),
        }
        if record_diagnostic:
            _record_runtime_diagnostic(
                state,
                code="unsupported_batched_response",
                message=f"模型输出包含多个 JSON 对象，未完成检查单元：{unit_name}",
                unit_name=str(unit_name),
                unit_idx=unit_idx,
                review_type=review_type,
                detail=detail,
            )
        return {
            "parsed_ok": False,
            "results": [],
            "findings": [],
            "error_code": "unsupported_batched_response",
            "validation_error": "Expected exactly one JSON object",
            "parse_detail": detail,
        }
    data = parsed_json.objects[0]

    if isinstance(data, dict) and "_error" in data:
        error_code = str(data.get("_error_code") or "llm_call_failed")
        _record_runtime_diagnostic(
            state,
            code=error_code,
            message=f"模型调用失败，未完成内涵质控单元：{unit_name}",
            unit_name=str(unit_name),
            unit_idx=unit_idx,
            review_type=review_type,
            detail={"error": str(data.get("_error") or "")[:300]},
        )
        return {
            "parsed_ok": False,
            "results": [],
            "findings": [],
            "error_code": error_code,
        }

    # Extract results array from JSON object
    items = []
    if isinstance(data, dict):
        items = data.get("results") or data.get("checkpoints") or []
    elif isinstance(data, list):
        items = data

    logger.info(
        "Unit '%s' LLM response: %d items, ids=%s",
        unit_name, len(items),
        [str(item.get("id", "")) for item in items[:8] if isinstance(item, dict)],
    )

    normalized_results: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        cp_id = str(item.get("id", "")).strip()
        cp_info = checkpoint_lookup.get(cp_id, {})
        cp_check = str(cp_info.get("check") or "").strip()
        # Prefer checkpoint-defined severity (authoritative); LLM-returned severity is unreliable
        cp_severity = str(cp_info.get("severity") or item.get("severity") or "").strip()

        # Extract fields
        reasoning = str(item.get("reasoning") or item.get("detail") or "").strip()
        recommendation = str(item.get("recommendation") or "").strip()

        # Extract result from inline label: 结论：[issue] xxx
        result = _extract_label_from_reasoning(reasoning)
        if not result:
            # Fallback: try legacy result field
            result = str(item.get("result", "")).strip().lower() if item.get("result") else ""
        if not result:
            # Last resort: keyword fallback
            result = _keyword_fallback(reasoning)

        result_source = "llm"
        result, reasoning, recommendation, source_override = _apply_conditional_default_pass_result(
            checkpoint=cp_info,
            result=result,
            reasoning=reasoning,
            recommendation=recommendation,
        )
        if source_override:
            result_source = source_override
        result, reasoning, recommendation, source_override = _apply_condition_obligation_na_as_pass_result(
            checkpoint=cp_info,
            result=result,
            reasoning=reasoning,
            recommendation=recommendation,
        )
        if source_override:
            result_source = source_override

        kb_query_hints = item.get("kb_query_hints") or []
        if isinstance(kb_query_hints, str):
            kb_query_hints = [kb_query_hints]

        normalized = _build_normalized_result(
            cp_id=cp_id,
            result=result,
            reasoning=reasoning,
            recommendation=recommendation,
            severity=cp_severity,
            source=result_source,
            confidence=_default_platform_confidence(result, cp_severity),
            kb_query_hints=[str(h) for h in kb_query_hints if str(h).strip()],
        )
        normalized_results.append(normalized)
        cp_info_for_finding = dict(cp_info)
        if cp_severity and not str(cp_info_for_finding.get("severity") or "").strip():
            cp_info_for_finding["severity"] = cp_severity
        finding = _build_platform_finding(
            cp_id=cp_id,
            result=result,
            reasoning=reasoning,
            recommendation=recommendation,
            kb_query_hints=[str(h) for h in kb_query_hints if str(h).strip()],
            cp_info=cp_info_for_finding,
            review_type=review_type,
            unit_name=unit_name,
            unit_idx=unit_idx,
            selected_section_ids=selected_section_ids,
            qc_verifier_context=qc_verifier_context,
            state=state,
            case_evidence_quote=str(item.get("evidence") or ""),
        )
        if finding is not None:
            findings.append(finding)

    return {
        "parsed_ok": True,
        "results": normalized_results,
        "findings": findings,
    }


def _default_platform_confidence(result: str, severity: str) -> float:
    """Provide a conservative confidence floor for platform-authored findings.

    Reasoning-unit findings intentionally skip the generic second-pass LLM
    assessor because the judgment already comes from a clinician-authored
    structured prompt. Without a baseline confidence, the generic guardrail
    layer treats every high-risk platform finding as 0%-confidence noise and
    incorrectly degrades it to `insufficient`.
    """
    risk_level = _severity_to_risk(severity)
    result_key = str(result or "").strip().lower()
    if result_key == "pass":
        return 0.82 if risk_level == "high" else 0.86
    if result_key == "needs_plan":
        return 0.72 if risk_level == "high" else 0.76
    if result_key == "fail":
        return 0.66 if risk_level == "high" else 0.72
    if result_key in {"na", "insufficient_info"}:
        return 0.45
    return 0.65


def _parse_document_response(
    raw: str,
    unit: dict,
    review_type: str,
    unit_idx: int,
    *,
    state: dict[str, Any] | None = None,
    model_name: str = "",
) -> dict[str, Any] | None:
    """Parse LLM response for summary/education units into a report section."""
    unit_name = unit.get("unit_name", "")
    unit_id = str(unit.get("unit_id") or unit.get("id") or unit_name or "")
    output_contract = unit.get("output_contract") if isinstance(unit.get("output_contract"), dict) else {}
    parsed_json = parse_chart_qc_json_output(raw)
    if not parsed_json.ok:
        logger.warning("Failed to parse document response for unit '%s'", unit_name)
        _record_runtime_diagnostic(
            state,
            code=parsed_json.error_code or "llm_output_parse_failed",
            message=f"模型输出无法解析，未完成文档型质控单元：{unit_name}",
            unit_name=str(unit_name),
            unit_idx=unit_idx,
            review_type=review_type,
            detail={
                "task": "run_reasoning_units",
                "unit_id": unit_id,
                "model_name": model_name,
                **parsed_json.diagnostic_detail(),
            },
        )
        return None
    data = parsed_json.objects[0]

    if isinstance(data, dict) and "_error" in data:
        logger.warning("LLM error for document unit '%s': %s", unit_name, data["_error"])
        return {
            "unit_name": unit_name,
            "unit_type": unit.get("unit_type", "summary"),
            "review_type": review_type,
            "unit_idx": unit_idx,
            "artifact_kind": output_contract.get("artifact_kind"),
            "template_id": output_contract.get("template_id"),
            "output": None,
            "error": str(data["_error"]),
        }

    return {
        "unit_name": unit_name,
        "unit_type": unit.get("unit_type", "summary"),
        "review_type": review_type,
        "unit_idx": unit_idx,
        "artifact_kind": output_contract.get("artifact_kind"),
        "template_id": output_contract.get("template_id"),
        "output": data,
    }


def _validate_document_completion(doc_output: dict[str, Any], unit: dict, state: GraphState) -> dict[str, Any]:
    """Validate summary/education output against basic completion policy."""
    policy = unit.get("completion_policy") or {}
    unit_type = str(doc_output.get("unit_type") or unit.get("unit_type") or "summary")
    raw_min_sections = policy.get("min_output_sections")
    if raw_min_sections is None:
        min_sections = 0 if unit_type == "education" else 1
    else:
        min_sections = int(raw_min_sections or 0)
    min_sections = max(0 if unit_type == "education" else 1, min_sections)
    require_chart_quote = bool(policy.get("all_checkpoints_required"))

    if doc_output.get("error"):
        return doc_output

    output = doc_output.get("output")
    if not isinstance(output, dict):
        doc_output["error"] = "文档输出不是有效 JSON 对象"
        return doc_output

    sections = output.get("sections")
    actual_sections = 0
    if isinstance(sections, list):
        actual_sections = sum(
            1
            for item in sections
            if isinstance(item, dict) and (str(item.get("heading") or "").strip() or str(item.get("content") or "").strip())
        )

    if actual_sections < min_sections:
        unit_name = str(unit.get("unit_name") or "")
        doc_output["error"] = (
            f"输出章节数不足：要求至少 {min_sections} 个章节，实际仅 {actual_sections} 个。"
        )
        state.setdefault("warnings", []).append({
            "node": "run_reasoning_units",
            "message": f"document unit {unit_name} produced only {actual_sections} sections (< {min_sections})",
        })

    if unit_type == "education" and actual_sections == 0 and min_sections == 0:
        key_points = output.get("key_points")
        safety_warnings = output.get("safety_warnings")
        has_body = bool(str(output.get("body") or "").strip())
        has_points = isinstance(key_points, list) and any(str(item or "").strip() for item in key_points)
        has_warnings = isinstance(safety_warnings, list) and any(str(item or "").strip() for item in safety_warnings)
        if not (has_body or has_points or has_warnings):
            unit_name = str(unit.get("unit_name") or "")
            error_text = "教育卡输出为空：未找到正文、要点或安全提醒。"
            if doc_output.get("error"):
                doc_output["error"] = f"{doc_output['error']} {error_text}".strip()
            else:
                doc_output["error"] = error_text
            state.setdefault("warnings", []).append({
                "node": "run_reasoning_units",
                "message": f"education unit {unit_name} produced empty content",
            })

    if require_chart_quote and not _document_output_has_chart_quotes(output):
        unit_name = str(unit.get("unit_name") or "")
        error_text = '输出未包含病历原文引用，未满足「必须引用病历原文」策略。'
        if doc_output.get("error"):
            doc_output["error"] = f"{doc_output['error']} {error_text}".strip()
        else:
            doc_output["error"] = error_text
        state.setdefault("warnings", []).append({
            "node": "run_reasoning_units",
            "message": f"document unit {unit_name} missing chart citations required by policy",
        })

    return doc_output


def _document_output_has_chart_quotes(output: dict[str, Any]) -> bool:
    """Check whether a document output contains explicit chart quote fields."""
    if not isinstance(output, dict):
        return False

    direct_quote_keys = ("evidence_quote", "source_quote", "chart_quote")
    for key in direct_quote_keys:
        if str(output.get(key) or "").strip():
            return True

    source_quotes = output.get("source_quotes")
    if isinstance(source_quotes, list) and any(str(item or "").strip() for item in source_quotes):
        return True

    sections = output.get("sections")
    if isinstance(sections, list):
        populated_sections = [
            item
            for item in sections
            if isinstance(item, dict) and (str(item.get("heading") or "").strip() or str(item.get("content") or "").strip())
        ]
        if populated_sections and all(
            any(str(item.get(key) or "").strip() for key in direct_quote_keys)
            for item in populated_sections
        ):
            return True

    return False


def _result_contract_status_aliases(result: str) -> set[str]:
    result_key = str(result or "").strip().lower()
    if result_key == "fail":
        return {"fail", "issue"}
    if result_key == "pass":
        return {"pass", "ok"}
    if result_key == "insufficient_info":
        return {"insufficient", "insufficient_info"}
    return {result_key} if result_key else set()


def _result_is_insufficient(result: str) -> bool:
    return bool(_result_contract_status_aliases(result) & {"insufficient", "insufficient_info"})


def _pharmacy_missingness_keys(state: dict[str, Any] | None) -> set[str]:
    if not isinstance(state, dict):
        return set()
    patient_facts = state.get("patient_facts")
    if not isinstance(patient_facts, dict):
        return set()
    pharmacy_core = patient_facts.get("pharmacy_core")
    if not isinstance(pharmacy_core, dict):
        return set()
    missingness = pharmacy_core.get("missingness")
    if not isinstance(missingness, list):
        return set()

    keys: set[str] = set()
    for item in missingness:
        if isinstance(item, dict):
            key = str(item.get("key") or "").strip()
            if key:
                keys.add(key)
        elif isinstance(item, str):
            key = item.strip()
            if key:
                keys.add(key)
    return keys


def _pharmacy_core_from_state(state: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(state, dict):
        return {}
    patient_facts = state.get("patient_facts")
    if not isinstance(patient_facts, dict):
        return {}
    pharmacy_core = patient_facts.get("pharmacy_core")
    return pharmacy_core if isinstance(pharmacy_core, dict) else {}


def _has_pharmacy_text(value: Any) -> bool:
    return bool(str(value or "").strip().lower() not in {"", "unknown", "none", "null", "nan", "未知", "不详", "无"})


def _pharmacy_item_source_backed(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    source_refs = item.get("source_refs")
    if isinstance(source_refs, list):
        return any(bool(ref) for ref in source_refs)
    return False


def _pharmacy_order_has_dose(order: dict[str, Any]) -> bool:
    return _has_pharmacy_text(order.get("dose_text") or order.get("dose")) or (
        _has_pharmacy_text(order.get("dose_value")) and _has_pharmacy_text(order.get("dose_unit"))
    )


def _complete_source_backed_pharmacy_order_count(state: dict[str, Any] | None) -> int:
    pharmacy_core = _pharmacy_core_from_state(state)
    orders = pharmacy_core.get("medication_orders")
    if not isinstance(orders, list):
        return 0
    count = 0
    for order in orders:
        if not isinstance(order, dict):
            continue
        if (
            _has_pharmacy_text(order.get("raw_name") or order.get("name"))
            and _pharmacy_order_has_dose(order)
            and _has_pharmacy_text(order.get("frequency"))
            and _has_pharmacy_text(order.get("route"))
            and _pharmacy_item_source_backed(order)
        ):
            count += 1
    return count


def _checkpoint_allows_complete_order_subset(cp_meta: dict[str, Any]) -> bool:
    policy = cp_meta.get("complete_order_subset_policy")
    if isinstance(policy, dict):
        return bool(policy.get("enabled")) and str(policy.get("missingness_key") or "") == "missing_medication_order_core_fields"
    return False


def _present_missingness_for_checkpoint(
    *,
    cp_meta: dict[str, Any],
    required_absent: set[str],
    missingness_keys: set[str],
    state: GraphState,
) -> list[str]:
    present = set(required_absent & missingness_keys)
    if (
        "missing_medication_order_core_fields" in present
        and _checkpoint_allows_complete_order_subset(cp_meta)
        and _complete_source_backed_pharmacy_order_count(state) > 0
    ):
        present.remove("missing_medication_order_core_fields")
    return sorted(present)


def _checkpoint_required_absent_missingness_keys(cp_meta: dict[str, Any]) -> set[str]:
    raw = (
        cp_meta.get("required_absent_missingness_keys")
        or cp_meta.get("required_missingness_absent")
        or []
    )
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return set()
    return {str(item).strip() for item in raw if str(item).strip()}


def _ensure_completion_finding(
    *,
    findings: list[dict],
    findings_by_cp: dict[str, dict],
    cp_meta_by_id: dict[str, dict],
    unit_name: str,
    review_type: str,
    unit_idx: int,
    checkpoint_id: str,
    result: dict[str, Any],
    state: GraphState,
) -> dict:
    finding = findings_by_cp.get(checkpoint_id)
    if finding is not None:
        return finding
    cp_meta = cp_meta_by_id.get(checkpoint_id, {})
    finding = _make_completion_finding(
        unit_name=unit_name,
        review_type=review_type,
        unit_idx=unit_idx,
        checkpoint_id=checkpoint_id,
        checkpoint_text=str(cp_meta.get("check") or ""),
        severity=str(result.get("severity") or cp_meta.get("severity") or ""),
        finding_type="insufficient_info",
        reasoning_path="该检查点未满足当前运行契约，已按策略降级为信息不足。",
        rule_ref=str(cp_meta.get("rule_ref") or ""),
        reference=str(cp_meta.get("reference") or ""),
        source=str(cp_meta.get("source") or "inline"),
        state=state,
    )
    findings.append(finding)
    findings_by_cp[checkpoint_id] = finding
    return finding


def _downgrade_finding_to_insufficient(finding: dict, reason: str) -> None:
    finding["finding_type"] = "insufficient_info"
    finding["risk_level"] = "low"
    finding["blocked"] = False
    finding["confidence_score"] = 0.45
    finding["evidence_queries"] = []
    finding["reasoning_path"] = (
        f"{finding.get('reasoning_path') or ''} {reason}"
    ).strip()


def _validate_completion(
    parsed_review: dict[str, Any],
    unit: dict,
    review_type: str,
    unit_idx: int,
    state: GraphState,
) -> list[dict]:
    """Validate review-unit output against completion_policy."""
    policy = unit.get("completion_policy") or {}
    checkpoints = unit.get("checkpoints") or []
    unit_name = unit.get("unit_name", "")
    findings = list(parsed_review.get("findings") or [])
    raw_results = list(parsed_review.get("results") or [])
    failed_checkpoint_ids = {
        str(item or "").strip()
        for item in (parsed_review.get("failed_checkpoint_ids") or [])
        if str(item or "").strip()
    }

    if not parsed_review.get("parsed_ok", False):
        return findings

    # Checkpoint metadata lookup for rule_ref/reference/source propagation (D7)
    cp_meta_by_id: dict[str, dict] = {}
    for cp in checkpoints:
        cid = str(cp.get("id") or "").strip()
        if cid:
            cp_meta_by_id[cid] = cp

    results_by_id = {
        str(item.get("id") or "").strip(): item
        for item in raw_results
        if str(item.get("id") or "").strip()
    }
    findings_by_cp = {
        str(item.get("_checkpoint_id") or "").strip(): item
        for item in findings
        if str(item.get("_checkpoint_id") or "").strip()
    }

    if policy.get("all_checkpoints_required") and checkpoints:
        cp_ids = [str(cp.get("id") or "").strip() for cp in checkpoints]
        matched = [cid for cid in cp_ids if cid in results_by_id]
        missing = [cid for cid in cp_ids if cid and cid not in results_by_id]
        logger.info(
            "Unit '%s' completion check: %d checkpoints, %d matched, %d missing. "
            "checkpoint_ids=%s, result_ids=%s",
            unit_name, len(cp_ids), len(matched), len(missing),
            cp_ids[:5], list(results_by_id.keys())[:5],
        )
        for cp in checkpoints:
            cp_id = str(cp.get("id") or "").strip()
            if not cp_id or cp_id in results_by_id:
                continue
            if cp_id in failed_checkpoint_ids:
                continue
            missing_finding = _make_completion_finding(
                unit_name=unit_name,
                review_type=review_type,
                unit_idx=unit_idx,
                checkpoint_id=cp_id,
                checkpoint_text=str(cp.get("check") or ""),
                severity=str(cp.get("severity") or ""),
                finding_type="insufficient_info" if policy.get("allow_insufficient_info", True) else "issue",
                reasoning_path="LLM 未返回该检查点的判定结果，未满足所有检查点必须回答策略。",
                rule_ref=str(cp.get("rule_ref") or ""),
                reference=str(cp.get("reference") or ""),
                source=str(cp.get("source") or "inline"),
                state=state,
            )
            if not policy.get("allow_insufficient_info", True):
                missing_finding["blocked"] = True
                state.setdefault("flags", {})["blocked"] = True
                state.setdefault("warnings", []).append({
                    "node": "run_reasoning_units",
                    "message": f"unit {unit_name} checkpoint {cp_id} missing and policy forbids insufficient_info",
                })
            findings.append(missing_finding)

    if not policy.get("allow_insufficient_info", True):
        for result in raw_results:
            if str(result.get("result") or "").strip().lower() != "insufficient_info":
                continue
            cp_id = str(result.get("id") or "").strip()
            finding = findings_by_cp.get(cp_id)
            if finding is None:
                _cp_meta = cp_meta_by_id.get(cp_id, {})
                finding = _make_completion_finding(
                    unit_name=unit_name,
                    review_type=review_type,
                    unit_idx=unit_idx,
                    checkpoint_id=cp_id,
                    checkpoint_text="",
                    severity=str(result.get("severity") or ""),
                    finding_type="issue",
                    reasoning_path="该检查点被标记为信息不足，但当前单元策略不允许信息不足判定。",
                    rule_ref=str(_cp_meta.get("rule_ref") or ""),
                    reference=str(_cp_meta.get("reference") or ""),
                    source=str(_cp_meta.get("source") or "inline"),
                    state=state,
                )
                findings.append(finding)
                findings_by_cp[cp_id] = finding
            else:
                finding["finding_type"] = "issue"
                finding["reasoning_path"] = (
                    f"{finding.get('reasoning_path') or ''} 当前单元策略不允许信息不足判定。"
                ).strip()
            finding["blocked"] = True
            state.setdefault("flags", {})["blocked"] = True
            state.setdefault("warnings", []).append({
                "node": "run_reasoning_units",
                "message": f"unit {unit_name} checkpoint {cp_id} returned insufficient_info but policy forbids it",
            })

    # Evidence-in-reasoning gate for non-platform findings only.
    # Platform findings (from run_reasoning_units) already receive case text via
    # section_texts + unit_fact_pack in the prompt. Their evidence constraint is
    # handled downstream by bind_evidence / aggregate_findings, which both bypass
    # platform findings via `_source_unit`. We do the same here for consistency.
    allow_insufficient = bool(policy.get("allow_insufficient_info", True))
    missing_evidence_action = str(policy.get("missing_evidence_action") or "block").strip().lower()
    if missing_evidence_action == "downgrade_to_insufficient" and not allow_insufficient:
        missing_evidence_action = "block"
    output_contract = unit.get("output_contract") if isinstance(unit.get("output_contract"), dict) else {}
    requires_direct_evidence = bool(output_contract.get("required_evidence_for_non_insufficient"))
    allowed_statuses = {
        str(item or "").strip().lower()
        for item in (output_contract.get("allowed_statuses") or [])
        if str(item or "").strip()
    }
    if allowed_statuses:
        for result in raw_results:
            cp_id = str(result.get("id") or "").strip()
            if not cp_id:
                continue
            result_key = str(result.get("result") or "").strip().lower()
            status_aliases = _result_contract_status_aliases(result_key)
            if status_aliases and status_aliases & allowed_statuses:
                continue
            finding = _ensure_completion_finding(
                findings=findings,
                findings_by_cp=findings_by_cp,
                cp_meta_by_id=cp_meta_by_id,
                unit_name=unit_name,
                review_type=review_type,
                unit_idx=unit_idx,
                checkpoint_id=cp_id,
                result=result,
                state=state,
            )
            _downgrade_finding_to_insufficient(
                finding,
                f"输出状态 {result_key or 'unknown'} 不在该单元允许状态内，已按契约降级为信息不足。",
            )

    missingness_keys = _pharmacy_missingness_keys(state)
    if missingness_keys:
        for result in raw_results:
            cp_id = str(result.get("id") or "").strip()
            if not cp_id:
                continue
            result_key = str(result.get("result") or "").strip().lower()
            if _result_is_insufficient(result_key):
                continue
            cp_meta = cp_meta_by_id.get(cp_id, {})
            required_absent = _checkpoint_required_absent_missingness_keys(cp_meta)
            present_missingness = _present_missingness_for_checkpoint(
                cp_meta=cp_meta,
                required_absent=required_absent,
                missingness_keys=missingness_keys,
                state=state,
            )
            if not present_missingness:
                continue
            finding = _ensure_completion_finding(
                findings=findings,
                findings_by_cp=findings_by_cp,
                cp_meta_by_id=cp_meta_by_id,
                unit_name=unit_name,
                review_type=review_type,
                unit_idx=unit_idx,
                checkpoint_id=cp_id,
                result=result,
                state=state,
            )
            _downgrade_finding_to_insufficient(
                finding,
                f"该检查点所需事实仍存在 missingness: {', '.join(present_missingness)}，已按契约降级为信息不足。",
            )
    for result in raw_results:
        if str(result.get("result") or "").strip().lower() != "fail":
            continue
        cp_id = str(result.get("id") or "").strip()
        finding = findings_by_cp.get(cp_id)

        # Platform findings usually rely on their prompt context, but packages can
        # opt in to a stricter direct-evidence contract for non-insufficient output.
        if finding and finding.get("_source_unit") and not requires_direct_evidence:
            continue

        evidence = str(result.get("evidence") or "").strip()
        reasoning_text = str(result.get("reasoning") or "").strip()
        trigger_conditions = []
        if isinstance(finding, dict):
            trigger = finding.get("trigger_conditions")
            trigger_conditions = trigger if isinstance(trigger, list) else [trigger]
        has_trigger_evidence = any(
            isinstance(trigger, dict) and bool(trigger.get("evidence_spans"))
            for trigger in trigger_conditions
        )
        has_chart_ref = bool(evidence) or has_trigger_evidence
        if not requires_direct_evidence:
            has_chart_ref = has_chart_ref or "病历具体情况" in reasoning_text
        if has_chart_ref:
            continue

        if finding is None:
            _cp_meta2 = cp_meta_by_id.get(cp_id, {})
            finding = _make_completion_finding(
                unit_name=unit_name,
                review_type=review_type,
                unit_idx=unit_idx,
                checkpoint_id=cp_id,
                checkpoint_text="",
                severity=str(result.get("severity") or ""),
                finding_type="issue",
                reasoning_path="该检查点判定为 fail，但未引用病历原文作为证据。",
                rule_ref=str(_cp_meta2.get("rule_ref") or ""),
                reference=str(_cp_meta2.get("reference") or ""),
                source=str(_cp_meta2.get("source") or "inline"),
                state=state,
            )
            findings.append(finding)
            findings_by_cp[cp_id] = finding
        if missing_evidence_action == "downgrade_to_insufficient":
            finding["finding_type"] = "insufficient_info"
            finding["risk_level"] = "low"
            finding["blocked"] = False
            finding["evidence_queries"] = []
            finding["reasoning_path"] = (
                f"{finding.get('reasoning_path') or ''} 因缺少病历原文证据，已按策略降级为信息不足。"
            ).strip()
        else:
            finding["blocked"] = True
            state.setdefault("flags", {})["blocked"] = True
            state.setdefault("warnings", []).append({
                "node": "run_reasoning_units",
                "message": f"unit {unit_name} checkpoint {cp_id} failed without chart evidence and was blocked by policy",
            })
            finding["reasoning_path"] = (
                f"{finding.get('reasoning_path') or ''} 因缺少病历原文证据，已按策略标记为 blocked。"
            ).strip()

    return findings


def _make_completion_finding(
    *,
    unit_name: str,
    review_type: str,
    unit_idx: int,
    checkpoint_id: str,
    checkpoint_text: str,
    severity: str,
    finding_type: str,
    reasoning_path: str,
    rule_ref: str = "",
    reference: str = "",
    source: str = "inline",
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    detail = checkpoint_text or "检查点执行不完整"
    finding = {
        "finding_type": finding_type,
        "risk_level": _severity_to_risk(severity),
        "title": f"[{unit_name}] {checkpoint_id}: {detail}",
        "reasoning_path": reasoning_path,
        "trigger_conditions": [{
            "checkpoint_id": checkpoint_id, "check": checkpoint_text,
            "rule_ref": rule_ref, "reference": reference, "source": source,
        }],
        "evidence_queries": [],
        "review_type": review_type,
        "rule_ref": rule_ref,
        "reference": reference,
        "source": source,
        "_checkpoint_id": checkpoint_id,
        "_checkpoint_severity": severity,
        "_checkpoint_evidence": "",
    }
    return record_unit_lineage(state, finding, str(unit_name), unit_idx)


def _record_unit_failure_diagnostic(
    unit: dict[str, Any],
    review_type: str,
    unit_idx: int,
    error_text: str,
    state: dict[str, Any] | None = None,
    *,
    code: str = "reasoning_unit_execution_failed",
) -> None:
    """Record unit execution failures as runtime diagnostics, not clinical findings."""
    unit_name = str(unit.get("unit_name") or f"unit_{unit_idx}")
    if code in _LLM_FAILURE_ERROR_CODES:
        message = f"模型调用失败，未完成内涵质控单元：{unit_name}"
    else:
        message = f"推理单元执行失败，未生成临床 finding：{unit_name}"
    _record_runtime_diagnostic(
        state,
        code=code,
        message=message,
        unit_name=unit_name,
        unit_idx=unit_idx,
        review_type=review_type,
        detail={"error": error_text[:300]},
    )


def _severity_to_risk(severity: str) -> str:
    """Convert Chinese severity label to risk level."""
    s = str(severity).strip()
    if "严重" in s:
        return "high"
    if "不合理" in s:
        return "medium"
    return "low"
