"""Phase 2: Skill-driven LLM reasoning node (platform-primary path).

The primary path uses compiled Skill DSL rules evaluated via LLM reasoning.
Legacy rule_engine fallback (``_run_legacy_fallback`` / ``_run_legacy_fallback_all``)
is retained **only** as a last-resort safety net that activates when the LLM is
unavailable or produces zero findings.  It is **not** the recommended execution
path.  When platform prewarm files are present (scan_summary.json, batch_*.json,
facts_contract_summary.json), the legacy fallback should never fire; any
``legacy_fallback_used`` warning in a platform-preheated scenario is treated as
an acceptance-gate failure (see ``accept_chart_qc_runtime.py``).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from app.graph.id_utils import backfill_finding_ids, stable_merge_fallback_key
from app.graph.nodes.finding_postprocess import normalize_finding_type
from app.graph.retrieval_context_budget import (
    MAX_MODEL_CHILD_EVIDENCE,
    bound_parent_contexts,
)
from app.graph.state import GraphState
from app.llm.integration import llm_skill_reasoning


# --- Runtime rule overrides (do NOT modify compiled_dsl_json) ---
# Cleared: framework filtering now handled by normalize_rules in load_skill_version.py
RULE_RUNTIME_OVERRIDES: dict[str, dict[str, Any]] = {}


def _clamp_actionable_finding(
    finding: dict[str, Any],
    state: GraphState,
    *,
    source: str,
) -> None:
    """Unified clamp for recovery and fallback findings.

    In ``insufficient_only`` mode (default), findings with actionable types
    (issue/needs_plan) are clamped to ``insufficient`` since they haven't been
    through the full LLM assess + evidence bind pipeline.

    In ``full`` mode, findings pass through unchanged (legacy behavior).
    In ``off`` mode, the finding is not added at all (caller should skip).
    """
    from app.core.config import get_settings
    mode = get_settings().coverage_recovery_mode

    # Normalize legacy types first
    ft = normalize_finding_type(str(finding.get("finding_type") or "insufficient"))
    finding["finding_type"] = ft

    if mode == "insufficient_only" and ft in ("issue", "needs_plan"):
        state.setdefault("warnings", []).append({
            "node": "run_skill_reasoning",
            "type": "recovery_clamp_applied",
            "source": source,
            "original_type": ft,
            "rule_id": finding.get("rule_id"),
        })
        finding["finding_type"] = "insufficient"
        finding["risk_level"] = "low"

# --- Missing fact key mapping (enum keys for missing_facts) ---
_MISSING_FACT_KEYS: dict[str, str] = {
    "年龄": "patient_age",
    "性别": "patient_gender",
    "体重": "patient_weight",
    "NIHSS": "nihss_score",
    "凝血": "coagulation_panel",
    "INR": "coagulation_panel",
    "血脂": "lipid_panel",
    "LDL-C": "lipid_panel",
    "头颅CT": "brain_imaging",
    "头颅MRI": "brain_imaging",
    "CTA": "brain_imaging",
    "肝功能": "liver_function",
    "肾功能": "renal_function",
    "血常规": "cbc_panel",
    "电解质": "electrolyte_panel",
}


def _checkpoint_to_fact_key(checkpoint: str) -> str:
    for keyword, key in _MISSING_FACT_KEYS.items():
        if keyword in checkpoint:
            return key
    return "other"


def _apply_runtime_override(rule_id: str, rule: dict[str, Any]) -> dict[str, Any]:
    override = RULE_RUNTIME_OVERRIDES.get(rule_id)
    if not override:
        return rule
    # override 优先级最高
    return {**rule, **override}

def _group_rules_by_med_group(rules: list[dict]) -> dict[str | None, list[dict]]:
    """按 target_med_group 分组规则。无 group 的归入 None 组。"""
    groups: dict[str | None, list[dict]] = {}
    for rule in rules:
        key = rule.get("target_med_group")
        groups.setdefault(key, []).append(rule)
    return groups


MAX_RULES_PER_LLM_CALL = 8
MAX_RECOVERY_FINDINGS_PER_REVIEW = 8


def _split_large_groups(groups: dict[str | None, list[dict]], max_per_call: int = MAX_RULES_PER_LLM_CALL) -> list[tuple[str, list[dict]]]:
    """Split groups with too many rules into smaller sub-groups."""
    result: list[tuple[str, list[dict]]] = []
    for name, rules in groups.items():
        label = name or "default"
        if len(rules) <= max_per_call:
            result.append((label, rules))
        else:
            for i in range(0, len(rules), max_per_call):
                result.append((f"{label}__part{i // max_per_call}", rules[i:i + max_per_call]))
    return result


def _reason_one_group(
    review_type: str,
    rules: list[dict],
    patient_summary: dict,
    review_label: str,
    runtime_context: dict[str, Any],
) -> tuple[list[dict], dict]:
    """对一组规则执行 LLM 推理，返回 (findings_list, meta_dict)。"""
    context = {
        "review_type": review_type,
        "skill_rules": rules,
        "patient_facts": patient_summary,
        "review_label": review_label,
        "runtime_context": runtime_context,
    }
    result, meta = llm_skill_reasoning(context)
    return result.get("findings") or [], meta


def _decision_rule_count(rules: list[dict[str, Any]]) -> int:
    count = 0
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        if rule.get("emits_finding") is False:
            continue
        if str(rule.get("rule_type") or "").lower() == "info_check":
            continue
        count += 1
    return count


def _expected_min_findings(decision_rule_count: int) -> int:
    if decision_rule_count <= 0:
        return 0
    return min(6, max(1, decision_rule_count // 4))


_RULE_META_KEYS = (
    "emits_finding", "dedupe_template", "dedupe_scope",
    "requires_medication", "target_med_group", "title_template",
    "checkpoint", "condition", "action", "retrieval_query_template",
)


def _record_legacy_fallback_warning(
    state: GraphState,
    *,
    review_type: str,
    reason: str,
    fallback_finding_count: int,
    diagnostics: dict[str, Any] | None = None,
) -> None:
    """Emit a ``legacy_fallback_used`` warning.

    This warning is a signal that the platform-primary LLM reasoning path did
    not complete successfully and the legacy rule engine had to step in.  For
    platform-preheated scenarios (prewarm files present), any such warning is
    treated as a hard failure in the acceptance gate.
    """
    warning: dict[str, Any] = {
        "node": "run_skill_reasoning",
        "type": "legacy_fallback_used",
        "review_type": review_type,
        "reason": reason[:240],
        "fallback_finding_count": int(max(fallback_finding_count, 0)),
    }
    if diagnostics:
        warning.update(
            {
                "llm_group_count": int(max(0, diagnostics.get("llm_group_count", 0))),
                "llm_event_count": int(max(0, diagnostics.get("llm_event_count", 0))),
                "llm_empty_result_groups": int(max(0, diagnostics.get("llm_empty_result_groups", 0))),
                "llm_validation_error_count": int(max(0, diagnostics.get("llm_validation_error_count", 0))),
                "llm_remote_error_count": int(max(0, diagnostics.get("llm_remote_error_count", 0))),
            }
        )
        reason_detail = str(diagnostics.get("reason_detail") or "").strip()
        warning["reason_detail"] = (reason_detail or reason)[:360]
    else:
        warning["reason_detail"] = reason[:360]
    state.setdefault("warnings", []).append(warning)


def _postprocess_finding(
    finding: dict, review_type: str, patient_facts: dict[str, Any],
    rule_meta: dict[str, Any] | None = None,
) -> bool:
    """后处理单个 finding，返回 True 表示应保留。"""
    # Merge rule metadata into finding (setdefault = LLM output wins)
    if rule_meta:
        for key in _RULE_META_KEYS:
            if key in rule_meta:
                finding.setdefault(key, rule_meta[key])
    finding["review_type"] = review_type
    finding.setdefault("finding_type", "to_verify")
    finding.setdefault("risk_level", "medium")
    finding.setdefault("reasoning_path", "")
    finding.setdefault("recommendation", "")
    finding.setdefault("evidence_queries", [])
    finding.setdefault("confidence_score", 0.65)
    rule_id = finding.get("rule_id", "")
    finding_rule = _apply_runtime_override(rule_id, finding)
    finding["trigger_conditions"] = _build_trigger_conditions(
        review_type, finding_rule, patient_facts
    )
    return finding["trigger_conditions"].get("emits_finding") is not False


def _annotate_with_derived_views(finding: dict[str, Any], state: GraphState) -> None:
    derived_views = state.get("derived_views") or {}
    derived_views_status = str(state.get("derived_views_status") or "").strip().lower()
    if derived_views_status not in {"ready", "partial"} or not derived_views:
        return

    derived_view_names = list(derived_views.keys())
    trigger = finding.get("trigger_conditions")
    if isinstance(trigger, dict):
        existing = trigger.get("derived_view_names") or []
        if not isinstance(existing, list):
            existing = []
        merged = []
        seen: set[str] = set()
        for item in list(existing) + derived_view_names:
            value = str(item or "").strip()
            if not value or value in seen:
                continue
            seen.add(value)
            merged.append(value)
        trigger["derived_view_names"] = merged
        trigger["derived_view_ai_label"] = "AI 归纳结果"
        trigger["used_derived_views"] = True

    note = f"已参考 AI 归纳结果（{', '.join(derived_view_names)}）。"
    reasoning = str(finding.get("reasoning_path") or "").strip()
    if note not in reasoning:
        finding["reasoning_path"] = f"{note} {reasoning}".strip()


def _finding_primary_medication(finding: dict[str, Any]) -> str:
    direct = str(finding.get("target_medication") or "").strip()
    if direct:
        return direct
    meds = finding.get("target_medications") or []
    if isinstance(meds, list):
        for item in meds:
            value = str(item or "").strip()
            if value:
                return value
    trigger = finding.get("trigger_conditions")
    if isinstance(trigger, dict):
        trigger_meds = trigger.get("target_medications") or []
        if isinstance(trigger_meds, list):
            for item in trigger_meds:
                value = str(item or "").strip()
                if value:
                    return value
        med_text = str(trigger.get("target_medication_text") or "").strip()
        if med_text:
            return med_text
    return ""


def _finding_merge_key(finding: dict[str, Any]) -> str:
    review_type = str(finding.get("review_type") or "")
    rule_id = str(finding.get("rule_id") or "").strip()
    medication = _finding_primary_medication(finding).lower()
    if rule_id or medication:
        return f"{review_type}::{rule_id}::{medication}"
    finding_id = str(finding.get("finding_id") or "").strip()
    if finding_id:
        return f"{review_type}::{finding_id}"
    return stable_merge_fallback_key(finding, review_type=review_type)


def _init_llm_diag(group_count: int) -> dict[str, Any]:
    return {
        "llm_group_count": int(max(group_count, 0)),
        "llm_event_count": 0,
        "llm_empty_result_groups": 0,
        "llm_validation_error_count": 0,
        "llm_remote_error_count": 0,
        "reason_detail": "",
    }


def _accumulate_llm_diag(diag: dict[str, Any], findings: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    diag["llm_event_count"] = int(diag.get("llm_event_count") or 0) + 1
    if not findings:
        diag["llm_empty_result_groups"] = int(diag.get("llm_empty_result_groups") or 0) + 1
    if meta.get("validation_error"):
        diag["llm_validation_error_count"] = int(diag.get("llm_validation_error_count") or 0) + 1
    if meta.get("remote_error"):
        diag["llm_remote_error_count"] = int(diag.get("llm_remote_error_count") or 0) + 1


def _apply_coverage_recovery(
    *,
    state: GraphState,
    review_type: str,
    decision_count: int,
    produced_count: int,
    all_findings: list[dict[str, Any]],
    patient_facts: dict[str, Any],
    skill_dsl_bundle: dict[str, dict[str, Any]],
) -> int:
    expected_min = _expected_min_findings(decision_count)
    if expected_min <= 0 or produced_count >= expected_min:
        return 0

    strict_mode = bool((state.get("runtime_options") or {}).get("strict_mode", True))
    try:
        from app.skills_runtime.rule_engine import run_rules

        candidates = run_rules(
            [review_type],
            patient_facts,
            strict_mode,
            skill_dsl_bundle=skill_dsl_bundle,
        )
    except Exception as exc:  # noqa: BLE001
        state.setdefault("warnings", []).append(
            {
                "node": "run_skill_reasoning",
                "type": "coverage_recovery_failed",
                "review_type": review_type,
                "reason": f"{type(exc).__name__}: {str(exc)[:180]}",
            }
        )
        return 0

    existing_keys = {
        _finding_merge_key(item)
        for item in all_findings
        if str(item.get("review_type") or "") == review_type
    }

    def _priority(item: dict[str, Any]) -> tuple[int, int]:
        finding_type = str(item.get("finding_type") or "").lower()
        risk = str(item.get("risk_level") or "").lower()
        type_rank = {
            "issue": 0,
            "unreasonable": 0,
            "needs_plan": 1,
            "to_verify": 1,
            "ok": 2,
            "reasonable": 2,
            "insufficient": 3,
            "insufficient_info": 3,
        }.get(finding_type, 4)
        risk_rank = {"high": 0, "medium": 1, "low": 2}.get(risk, 3)
        return type_rank, risk_rank

    # Build rule_meta lookup for pre-filtering (Codex round-4 P0-1, round-7 dual-key)
    rules = (skill_dsl_bundle.get(review_type) or {}).get("rules") or []
    rules_by_id: dict[str, dict[str, Any]] = {}
    for r in rules:
        if not isinstance(r, dict):
            continue
        for _kf in ("rule_id", "id"):
            _k = str(r.get(_kf) or "").strip()
            if _k and _k not in rules_by_id:
                rules_by_id[_k] = r

    # Non-emitting collection buckets (shared with main path)
    recovery_missing_facts: list[str] = state.get("missing_facts") or []
    recovery_missing_facts_raw: dict[str, list[str]] = state.get("missing_facts_raw") or {}
    recovery_checked_facts: dict[str, str] = state.get("checked_facts") or {}

    added = 0
    for raw in sorted(candidates, key=_priority):
        item = dict(raw or {})
        item["review_type"] = review_type
        key = _finding_merge_key(item)
        if key in existing_keys:
            continue

        # Pre-filter via rule_meta lookup (not candidate's own fields)
        rule_id = str(item.get("rule_id") or "").strip()
        rm = rules_by_id.get(rule_id) or {}
        if not rm:
            # Fallback: try candidate's 'id' field
            alt_id = str(item.get("id") or "").strip()
            if alt_id:
                rm = rules_by_id.get(alt_id) or {}
        if not rm:
            # Unknown rule — fail-closed (round-7): do not inject into actionable
            state.setdefault("warnings", []).append({
                "node": "run_skill_reasoning",
                "type": "coverage_recovery_unknown_rule",
                "review_type": review_type,
                "rule_id": rule_id,
                "reason": "candidate rule_id not found in skill_dsl_bundle; skipped (fail-closed)",
            })
            existing_keys.add(key)
            continue
        if rm.get("emits_finding") is False:
            _collect_non_emitting(
                item, recovery_missing_facts, recovery_missing_facts_raw, recovery_checked_facts,
            )
            existing_keys.add(key)
            continue
        if str(rm.get("rule_type") or "").lower() == "info_check":
            _collect_non_emitting(
                item, recovery_missing_facts, recovery_missing_facts_raw, recovery_checked_facts,
            )
            existing_keys.add(key)
            continue

        # Run through postprocess pipeline (same as main LLM path)
        emits = _postprocess_finding(item, review_type, patient_facts, rule_meta=rm)
        if not emits:
            _collect_non_emitting(
                item, recovery_missing_facts, recovery_missing_facts_raw, recovery_checked_facts,
            )
            existing_keys.add(key)
            continue

        # Apply unified clamp (recovery + fallback share this logic)
        from app.core.config import get_settings
        if get_settings().coverage_recovery_mode == "off":
            existing_keys.add(key)
            continue
        _clamp_actionable_finding(item, state, source="coverage_recovery")


        all_findings.append(item)
        existing_keys.add(key)
        added += 1
        if produced_count + added >= expected_min:
            break
        if added >= MAX_RECOVERY_FINDINGS_PER_REVIEW:
            break

    # Persist non-emitting data back to state
    if recovery_missing_facts:
        state["missing_facts"] = recovery_missing_facts
    if recovery_missing_facts_raw:
        state["missing_facts_raw"] = recovery_missing_facts_raw
    if recovery_checked_facts:
        state["checked_facts"] = recovery_checked_facts

    if added > 0:
        state.setdefault("warnings", []).append(
            {
                "node": "run_skill_reasoning",
                "type": "coverage_recovery_applied",
                "review_type": review_type,
                "produced_count": produced_count,
                "decision_rule_count": decision_count,
                "expected_min_findings": expected_min,
                "recovered_count": added,
            }
        )
    return added


def run_skill_reasoning(state: GraphState) -> GraphState:
    """Evaluate patient facts against Skill rules using LLM reasoning.

    The LLM receives:
    1. The Skill's compiled DSL rules (from load_skill_version)
    2. The patient's full structured facts (from extract_patient_facts)
    3. The review type context

    It returns structured findings with evidence_queries for downstream retrieval.
    """
    skill_dsl_bundle: dict[str, dict[str, Any]] = state.get("skill_dsl_bundle") or {}
    skill_meta_bundle: dict[str, dict[str, Any]] = state.get("skill_meta_bundle") or {}
    patient_facts: dict[str, Any] = state.get("patient_facts") or {}
    review_types: list[str] = state.get("review_types") or []

    if not review_types:
        return state

    rule_review_types = [
        review_type
        for review_type in review_types
        if (skill_meta_bundle.get(review_type) or {}).get("reasoning_mode") != "platform_prompt"
    ]
    if not rule_review_types:
        return state

    all_findings: list[dict[str, Any]] = []
    produced_by_review: dict[str, int] = {}
    decision_rules_by_review: dict[str, int] = {}
    llm_diag_by_review: dict[str, dict[str, Any]] = {}
    missing_facts: list[str] = list(state.get("missing_facts") or [])
    missing_facts_raw: dict[str, list[str]] = dict(state.get("missing_facts_raw") or {})
    checked_facts: dict[str, str] = dict(state.get("checked_facts") or {})

    for review_type in rule_review_types:
        dsl = skill_dsl_bundle.get(review_type) or {}
        rules = dsl.get("rules")
        if not isinstance(rules, list) or not rules:
            # No Skill rules for this review type — skip LLM reasoning
            continue
        decision_rules_by_review[review_type] = _decision_rule_count(rules)
        produced_by_review.setdefault(review_type, 0)

        # Build rule lookup table for metadata propagation
        rules_by_id = {str(r.get("rule_id", "")): r for r in rules if r.get("rule_id")}

        # Build a concise patient summary for the LLM context
        patient_summary = _build_patient_summary(patient_facts)
        review_label = _review_type_label(review_type)
        runtime_context = _build_runtime_context(state, review_type)

        # 按 target_med_group 分组，再拆分大组
        groups = _group_rules_by_med_group(rules)
        split_groups = _split_large_groups(groups)
        diag = _init_llm_diag(len(split_groups))
        llm_diag_by_review[review_type] = diag

        if len(split_groups) <= 1:
            # 只有一组，不需要并行，直接调用（避免线程开销）
            try:
                findings, meta = _reason_one_group(
                    review_type, split_groups[0][1], patient_summary, review_label, runtime_context
                )
                state.setdefault("llm_events", []).append(meta)
                _accumulate_llm_diag(diag, findings, meta)
                for finding in findings:
                    rm = rules_by_id.get(str(finding.get("rule_id", "")))
                    if _postprocess_finding(finding, review_type, patient_facts, rule_meta=rm):
                        _annotate_with_derived_views(finding, state)
                        all_findings.append(finding)
                        produced_by_review[review_type] = produced_by_review.get(review_type, 0) + 1
                    else:
                        _collect_non_emitting(finding, missing_facts, missing_facts_raw, checked_facts)
            except Exception as exc:
                state.setdefault("warnings", []).append(
                    {
                        "node": "run_skill_reasoning",
                        "message": f"skill_reasoning fallback for {review_type}: {type(exc).__name__}: {str(exc)[:200]}",
                    }
                )
                diag["reason_detail"] = f"single_group_exception:{type(exc).__name__}"
                _run_legacy_fallback(
                    state,
                    review_type,
                    patient_facts,
                    reason=f"llm_exception:{type(exc).__name__}",
                    diagnostics=diag,
                )
        else:
            # 多组并行调用 LLM
            max_workers = min(4, len(split_groups))
            group_errors: list[str] = []
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(
                        _reason_one_group, review_type, group_rules,
                        patient_summary, review_label, runtime_context
                    ): group_name
                    for group_name, group_rules in split_groups
                }
                for future in as_completed(futures):
                    group_name = futures[future]
                    try:
                        findings, meta = future.result()
                        state.setdefault("llm_events", []).append(meta)
                        _accumulate_llm_diag(diag, findings, meta)
                        for finding in findings:
                            rm = rules_by_id.get(str(finding.get("rule_id", "")))
                            if _postprocess_finding(finding, review_type, patient_facts, rule_meta=rm):
                                _annotate_with_derived_views(finding, state)
                                all_findings.append(finding)
                                produced_by_review[review_type] = produced_by_review.get(review_type, 0) + 1
                            else:
                                _collect_non_emitting(finding, missing_facts, missing_facts_raw, checked_facts)
                    except Exception as exc:
                        group_errors.append(
                            f"{review_type}/{group_name}: {type(exc).__name__}: {str(exc)[:200]}"
                        )

            if group_errors:
                diag["reason_detail"] = " | ".join(group_errors)[:360]
                state.setdefault("warnings", []).extend([
                    {
                        "node": "run_skill_reasoning",
                        "message": f"skill_reasoning group failed: {e}",
                    }
                    for e in group_errors
                ])

    if all_findings:
        for review_type, decision_count in decision_rules_by_review.items():
            produced_count = int(produced_by_review.get(review_type) or 0)
            added = _apply_coverage_recovery(
                state=state,
                review_type=review_type,
                decision_count=decision_count,
                produced_count=produced_count,
                all_findings=all_findings,
                patient_facts=patient_facts,
                skill_dsl_bundle=skill_dsl_bundle,
            )
            if added:
                produced_by_review[review_type] = produced_count + added
        backfill_finding_ids(all_findings)
        # Append to existing findings (may have been populated by run_reasoning_units)
        existing_findings = state.get("findings") or []
        state["findings"] = existing_findings + all_findings
    elif (
        rule_review_types
        and not state.get("findings")
        and not state.get("platform_document_outputs")
        and not state.get("platform_reasoning_executed")
    ):
        # Neither LLM nor fallback produced findings
        for diag in llm_diag_by_review.values():
            if not str(diag.get("reason_detail") or "").strip():
                diag["reason_detail"] = "llm_no_findings"
        _run_legacy_fallback_all(
            state,
            rule_review_types,
            patient_facts,
            reason="llm_no_findings",
            diagnostics_by_review=llm_diag_by_review,
        )

    # Persist non-emitting finding data
    if missing_facts:
        state["missing_facts"] = missing_facts
    if missing_facts_raw:
        state["missing_facts_raw"] = missing_facts_raw
    if checked_facts:
        state["checked_facts"] = checked_facts

    return state


def _collect_non_emitting(
    finding: dict[str, Any],
    missing_facts: list[str],
    missing_facts_raw: dict[str, list[str]],
    checked_facts: dict[str, str],
) -> None:
    """Route non-emitting findings into missing_facts or checked_facts."""
    ft = finding.get("finding_type", "")
    checkpoint = finding.get("checkpoint", "") or finding.get("rule_id", "")
    if ft in ("insufficient", "insufficient_info", "to_verify"):
        fact_key = _checkpoint_to_fact_key(checkpoint)
        if fact_key not in missing_facts:
            missing_facts.append(fact_key)
        # Append raw text (deduped, max 5 per key)
        raw_list = missing_facts_raw.setdefault(fact_key, [])
        raw_text = checkpoint[:60]
        if raw_text and raw_text not in raw_list and len(raw_list) < 5:
            raw_list.append(raw_text)
    elif ft in ("ok", "reasonable"):
        conclusion = (finding.get("conclusion") or finding.get("reasoning_path") or "")[:80]
        if checkpoint:
            checked_facts[checkpoint] = conclusion


def _ensure_finding_ids(findings: list[dict[str, Any]]) -> None:
    backfill_finding_ids(findings)


def _run_legacy_fallback(
    state: GraphState,
    review_type: str,
    patient_facts: dict[str, Any],
    *,
    reason: str = "fallback",
    diagnostics: dict[str, Any] | None = None,
) -> int:
    """Legacy fallback (safety-net only): run the hardcoded rule engine for a single review_type.

    This is **not** the recommended path and should **never** fire when platform
    prewarm files are present.  It activates only when the LLM is unavailable or
    returns no findings, providing a last-resort safety-net baseline.
    Any invocation emits a ``legacy_fallback_used`` warning which is treated as
    an acceptance-gate hard failure for platform-preheated scenarios.
    """
    fallback_count = 0
    try:
        from app.skills_runtime.rule_engine import run_rules

        skill_dsl_bundle = state.get("skill_dsl_bundle") or {}
        strict_mode = bool((state.get("runtime_options") or {}).get("strict_mode", True))
        findings = run_rules(
            [review_type],
            patient_facts,
            strict_mode,
            skill_dsl_bundle=skill_dsl_bundle,
        )
        # Defensive: ensure every finding has review_type + normalize + clamp
        from app.core.config import get_settings
        _mode = get_settings().coverage_recovery_mode
        for f in findings:
            if not f.get("review_type"):
                f["review_type"] = review_type
            # Normalize legacy types (reasonable/unreasonable/to_verify → new enum)
            f["finding_type"] = normalize_finding_type(
                str(f.get("finding_type") or "insufficient")
            )
            if _mode != "off":
                _clamp_actionable_finding(f, state, source="legacy_fallback")
        if _mode == "off":
            findings = []
        existing = state.get("findings") or []
        merged_findings = existing + findings
        _ensure_finding_ids(merged_findings)
        state["findings"] = merged_findings
        fallback_count = len(findings)
        _record_legacy_fallback_warning(
            state,
            review_type=review_type,
            reason=reason,
            fallback_finding_count=fallback_count,
            diagnostics=diagnostics,
        )
    except Exception:
        state.setdefault("warnings", []).append(
            {
                "node": "run_skill_reasoning",
                "type": "legacy_fallback_failed",
                "review_type": review_type,
                "reason": reason[:240],
            }
        )
    return fallback_count


def _run_legacy_fallback_all(
    state: GraphState,
    review_types: list[str],
    patient_facts: dict[str, Any],
    *,
    reason: str = "fallback_all",
    diagnostics_by_review: dict[str, dict[str, Any]] | None = None,
) -> int:
    """Legacy fallback (safety-net only): run the hardcoded rule engine for all review_types.

    This is **not** the recommended path and should **never** fire when platform
    prewarm files are present.  It activates only when the LLM reasoning fails
    or produces zero findings across all review types, providing a last-resort
    safety-net baseline.  Any invocation emits ``legacy_fallback_used`` warnings
    which are treated as acceptance-gate hard failures for platform-preheated
    scenarios.
    """
    fallback_count = 0
    try:
        from app.skills_runtime.rule_engine import run_rules

        skill_dsl_bundle = state.get("skill_dsl_bundle") or {}
        strict_mode = bool((state.get("runtime_options") or {}).get("strict_mode", True))
        findings = run_rules(
            review_types,
            patient_facts,
            strict_mode,
            skill_dsl_bundle=skill_dsl_bundle,
        )
        # Defensive: warn and skip findings that lack review_type
        # (should not happen after M2 — run_rules now sets review_type)
        from app.core.config import get_settings
        _mode = get_settings().coverage_recovery_mode
        valid_findings = []
        for f in findings:
            if not f.get("review_type"):
                state.setdefault("warnings", []).append({
                    "node": "run_skill_reasoning",
                    "message": f"finding {f.get('finding_id', '?')} missing review_type in fallback_all, skipped",
                })
                continue
            # Normalize legacy types + clamp
            f["finding_type"] = normalize_finding_type(
                str(f.get("finding_type") or "insufficient")
            )
            if _mode == "off":
                continue
            _clamp_actionable_finding(f, state, source="legacy_fallback_all")
            valid_findings.append(f)
        _ensure_finding_ids(valid_findings)
        state["findings"] = valid_findings
        fallback_count = len(valid_findings)
        counts: dict[str, int] = {}
        for item in valid_findings:
            rt = str(item.get("review_type") or "unknown")
            counts[rt] = counts.get(rt, 0) + 1
        if not counts:
            for rt in review_types:
                counts[str(rt)] = 0
        for rt, cnt in counts.items():
            _record_legacy_fallback_warning(
                state,
                review_type=rt,
                reason=reason,
                fallback_finding_count=cnt,
                diagnostics=(diagnostics_by_review or {}).get(rt),
            )
    except Exception:
        state.setdefault("warnings", []).append(
            {
                "node": "run_skill_reasoning",
                "type": "legacy_fallback_failed",
                "review_type": ",".join(review_types[:4]) if review_types else "none",
                "reason": reason[:240],
            }
        )
    return fallback_count


def _build_patient_summary(patient_facts: dict[str, Any]) -> dict[str, Any]:
    """Build a concise patient summary for LLM context, keeping it within token budget."""
    profile = patient_facts.get("document_profile") or {}
    medications = patient_facts.get("medications") or []
    medication_names: list[str] = []
    for item in medications:
        if isinstance(item, dict):
            value = str(item.get("name") or "").strip()
        else:
            value = str(item or "").strip()
        if value:
            medication_names.append(value)
    course_event_items = patient_facts.get("course_events") or []
    course_event_lines: list[str] = []
    for item in course_event_items:
        if isinstance(item, dict):
            value = " ".join(
                part
                for part in [
                    str(item.get("time") or "").strip(),
                    str(item.get("event") or "").strip(),
                ]
                if part
            ).strip()
        else:
            value = str(item or "").strip()
        if value:
            course_event_lines.append(value)
    return {
        "chief_complaint": patient_facts.get("chief_complaint") or "",
        "known_allergies": patient_facts.get("known_allergies") or "",
        "comorbidities": patient_facts.get("comorbidities") or [],
        "diagnoses": (patient_facts.get("diagnoses") or profile.get("diagnoses") or [])[:20],
        "medication_names": (medication_names or profile.get("medication_names") or [])[:20],
        "medication_lines": (profile.get("medication_lines") or [])[:30],
        "lab_lines": (profile.get("lab_lines") or [])[:20],
        "vital_lines": (profile.get("vital_lines") or [])[:10],
        "imaging_lines": (profile.get("imaging_lines") or [])[:10],
        "course_events": (course_event_lines or profile.get("course_events") or [])[:15],
        "clinical_flags": patient_facts.get("clinical_flags") or {},
    }


def _build_runtime_context(state: GraphState, review_type: str | None = None) -> dict[str, Any]:
    resolved_rule_assets_bundle = state.get("resolved_rule_assets_bundle") or {}
    resolved_rule_assets = (
        resolved_rule_assets_bundle.get(review_type)
        if review_type and isinstance(resolved_rule_assets_bundle, dict)
        else None
    )
    if not isinstance(resolved_rule_assets, list):
        resolved_rule_assets = state.get("resolved_rule_assets") or []
    compact_rule_assets: list[dict[str, Any]] = []
    for item in resolved_rule_assets[:24]:
        rule_card = item.get("rule_card_json") if isinstance(item, dict) else {}
        output_template = rule_card.get("output_template") if isinstance(rule_card, dict) else {}
        compact_rule_assets.append(
            {
                "rule_id": str(item.get("rule_id") or ""),
                "collection_id": str(item.get("collection_id") or ""),
                "rule_name": str(item.get("rule_name") or ""),
                "required_views": (rule_card.get("required_views") or [])[:6] if isinstance(rule_card, dict) else [],
                "trigger_hints": (rule_card.get("trigger_hints") or [])[:8] if isinstance(rule_card, dict) else [],
                "judgment_instruction": str(rule_card.get("judgment_instruction") or "")[:280]
                if isinstance(rule_card, dict)
                else "",
                "output_template": output_template if isinstance(output_template, dict) else {},
            }
        )

    reference_scope_bundle = state.get("reference_scope_bundle") or {}
    reference_scope = (
        reference_scope_bundle.get(review_type)
        if review_type and isinstance(reference_scope_bundle, dict)
        else None
    )
    if not isinstance(reference_scope, dict):
        reference_scope = state.get("reference_scope") or {}

    resolved_data_sources_bundle = state.get("resolved_data_sources_bundle") or {}
    resolved_data_sources = (
        resolved_data_sources_bundle.get(review_type)
        if review_type and isinstance(resolved_data_sources_bundle, dict)
        else None
    )
    if not isinstance(resolved_data_sources, list):
        resolved_data_sources = state.get("resolved_data_sources") or []

    resolved_rule_scope = {}
    if review_type:
        resolved_rule_scope = (
            ((state.get("skill_meta_bundle") or {}).get(review_type) or {}).get("resolved_rule_scope") or {}
        )

    compact_citation_registry: dict[str, list[dict[str, Any]]] = {}
    rule_citation_registry_bundle = state.get("rule_citation_registry_bundle") or {}
    rule_citation_registry = (
        rule_citation_registry_bundle.get(review_type)
        if review_type and isinstance(rule_citation_registry_bundle, dict)
        else None
    )
    if isinstance(rule_citation_registry, dict):
        for rule_ref, entries in list(rule_citation_registry.items())[:24]:
            compact_entries: list[dict[str, Any]] = []
            for entry in entries[:2]:
                if not isinstance(entry, dict):
                    continue
                compact_entries.append(
                    {
                        "source_type": str(entry.get("source_type") or ""),
                        "doc_title": str(entry.get("doc_title") or ""),
                        "heading": str(entry.get("heading") or ""),
                        "line_no": int(entry.get("line_no") or 0),
                        "quote_text": str(entry.get("quote_text") or "")[:220],
                    }
                )
            if compact_entries:
                compact_citation_registry[str(rule_ref)] = compact_entries

    authoring_bundle_by_review = state.get("skill_authoring_bundle") or {}
    authoring_bundle = (
        authoring_bundle_by_review.get(review_type)
        if review_type and isinstance(authoring_bundle_by_review, dict)
        else None
    )
    if not isinstance(authoring_bundle, dict):
        authoring_bundle = {}

    kb_evidence_bundle = state.get("kb_evidence_context") or {}
    kb_evidence = (
        kb_evidence_bundle.get(review_type)
        if review_type and isinstance(kb_evidence_bundle, dict)
        else None
    )
    if not isinstance(kb_evidence, dict):
        kb_evidence = {}
    # Gateway budgets are per retrieval call. A review can issue one call per
    # rule, so re-apply the single model-facing budget after aggregation.
    compact_kb_parent_contexts = bound_parent_contexts(
        kb_evidence.get("parent_contexts") or []
    )

    return {
        "run_id": state.get("run_id"),
        "facts_contract_id": state.get("facts_contract_id"),
        "catalog_id": state.get("catalog_id"),
        "catalog_hash": state.get("catalog_hash"),
        "report_template_id": state.get("report_template_id"),
        "method_compile_hash": state.get("method_compile_hash"),
        "authoring_bundle": authoring_bundle,
        "llm_config_version": state.get("llm_config_version"),
        "case_basic": state.get("case_basic") or {},
        "clinical_facts": state.get("clinical_decision_facts") or {},
        "resolved_rule_assets": compact_rule_assets,
        "resolved_rule_scope": {
            "requested_collection_ids": (resolved_rule_scope.get("requested_collection_ids") or [])[:20],
            "resolved_collection_ids": (resolved_rule_scope.get("resolved_collection_ids") or [])[:20],
            "resolved_rule_ids": (resolved_rule_scope.get("resolved_rule_ids") or [])[:40],
            "source": resolved_rule_scope.get("source") or "capability_fallback",
        },
        "reference_scope": {
            "collection_ids": (reference_scope.get("collection_ids") or [])[:20],
            "doc_ids": (reference_scope.get("doc_ids") or [])[:40],
            "source": reference_scope.get("source") or "skill_binding",
        },
        "resolved_data_sources": [
            {
                "table_id": str(item.get("table_id") or ""),
                "table_name": str(item.get("table_name") or ""),
                "column_names": (item.get("column_names") or [])[:20],
                "row_count": int(item.get("row_count") or 0),
            }
            for item in resolved_data_sources[:12]
            if isinstance(item, dict)
        ],
        "rule_citation_registry": compact_citation_registry,
        "kb_evidence_context": {
            "chunks": [
                {
                    "chunk_id": str(item.get("chunk_id") or ""),
                    "doc_title": str(item.get("doc_title") or ""),
                    "page_no": item.get("page_no"),
                    "text": str(item.get("text") or "")[:500],
                }
                for item in (kb_evidence.get("chunks") or [])[
                    :MAX_MODEL_CHILD_EVIDENCE
                ]
                if isinstance(item, dict)
            ],
            "parent_contexts": compact_kb_parent_contexts,
        },
        "derived_views": state.get("derived_views") or {},
    }


def _review_type_label(review_type: str) -> str:
    labels = {
        "stroke_medication_review": "脑卒中用药分析",
        "pneumonia_medication_review": "肺炎用药分析",
        "ppi_medication_review": "PPI 用药分析",
        "antibiotic_medication_review": "抗菌药用药分析",
        "medication_analysis_case_review": "全量用药分析",
        "chart_qc_case_review": "病历质控",
    }
    return labels.get(review_type, review_type)


def _build_trigger_conditions(
    review_type: str, finding: dict[str, Any], patient_facts: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Generate structured trigger_conditions dict.

    target_medications 3-level binding priority:
      1. LLM structured output (finding.target_medications)
      2. Rule binding (rule.target_med_group → match from patient meds)
      3. Text parsing fallback (extract from reasoning/recommendation)
    """
    label = _review_type_label(review_type)
    rule_id = finding.get("rule_id", "")
    checkpoint = finding.get("checkpoint", "") or finding.get("rule_id", "")
    target_med = finding.get("target_medication", "")
    emits_finding = finding.get("emits_finding", True)
    rule_kind = finding.get("rule_kind", "normal")

    # 3-level target_medications binding
    target_meds = finding.get("target_medications") or []
    if not target_meds and target_med:
        target_meds = [target_med]
    if not target_meds:
        related = finding.get("related_medications") or []
        if isinstance(related, list):
            target_meds = [str(item).strip() for item in related if str(item).strip()]
    if not target_meds and finding.get("target_med_group") and patient_facts:
        # Try to match from patient medication list
        profile = patient_facts.get("document_profile") or {}
        all_meds = profile.get("medication_names") or []
        group = finding.get("target_med_group", "")
        # Simple match: check if any med name is in the rule text
        for med in all_meds:
            if med and checkpoint and med in checkpoint:
                target_meds.append(med)
        target_meds = target_meds[:5]

    # normalize and cap
    seen_target: set[str] = set()
    normalized_target_meds: list[str] = []
    for med in target_meds:
        value = str(med or "").strip()
        if not value or value in seen_target:
            continue
        seen_target.add(value)
        normalized_target_meds.append(value)
        if len(normalized_target_meds) >= 5:
            break
    target_meds = normalized_target_meds
    if not target_med and target_meds:
        target_med = target_meds[0]

    # evidence_spans: machine evidence first, LLM claim fallback
    evidence_spans = finding.get("evidence_spans") or []
    if not evidence_spans:
        # LLM claim fallback: extract from trigger_evidence
        trigger_evidence = (finding.get("trigger_evidence") or "").strip()
        if trigger_evidence:
            evidence_spans = [trigger_evidence[:200]]

    # Generate dedupe_key from template if available
    dedupe_template = finding.get("dedupe_template", "")
    dedupe_key = finding.get("dedupe_key") or ""
    if not dedupe_key and dedupe_template:
        try:
            dedupe_key = dedupe_template.format(
                rule_id=rule_id,
                target_med_group=finding.get("target_med_group") or "generic",
            )
        except (KeyError, IndexError):
            dedupe_key = rule_id
    if not dedupe_key:
        dedupe_key = rule_id

    # Generate title from template if available
    title_template = finding.get("title_template", "")
    title = ""
    if title_template:
        try:
            title = title_template.format(checkpoint=checkpoint)
        except (KeyError, IndexError):
            title = f"{label}: {checkpoint}"
    else:
        title = f"{label}: {checkpoint}"

    return {
        "rule_id": rule_id,
        "rule_type": finding.get("rule_type", "medication_review"),
        "requires_medication": finding.get("requires_medication", False),
        "emits_finding": emits_finding,
        "rule_kind": rule_kind,
        "title": title,
        "dedupe_key": dedupe_key,
        "target_medications": target_meds,
        "target_medication_text": target_med or "",
        "facts_id": finding.get("facts_id") or rule_id,
        "evidence_spans": evidence_spans,
    }
