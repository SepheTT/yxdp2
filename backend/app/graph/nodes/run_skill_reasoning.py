"""Phase 2: Skill-driven LLM reasoning node.

Replaces the old run_rule_engine.py for the primary review path.
Falls back to the legacy rule_engine when LLM is unavailable.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from app.graph.state import GraphState
from app.llm.integration import llm_skill_reasoning


# --- Runtime rule overrides (do NOT modify compiled_dsl_json) ---
# Cleared: framework filtering now handled by normalize_rules in load_skill_version.py
RULE_RUNTIME_OVERRIDES: dict[str, dict[str, Any]] = {}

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
) -> tuple[list[dict], dict]:
    """对一组规则执行 LLM 推理，返回 (findings_list, meta_dict)。"""
    context = {
        "review_type": review_type,
        "skill_rules": rules,
        "patient_facts": patient_summary,
        "review_label": review_label,
    }
    result, meta = llm_skill_reasoning(context)
    return result.get("findings") or [], meta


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
) -> None:
    state.setdefault("warnings", []).append(
        {
            "node": "run_skill_reasoning",
            "type": "legacy_fallback_used",
            "review_type": review_type,
            "reason": reason[:240],
            "fallback_finding_count": int(max(fallback_finding_count, 0)),
        }
    )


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


def run_skill_reasoning(state: GraphState) -> GraphState:
    """Evaluate patient facts against Skill rules using LLM reasoning.

    The LLM receives:
    1. The Skill's compiled DSL rules (from load_skill_version)
    2. The patient's full structured facts (from extract_patient_facts)
    3. The review type context

    It returns structured findings with evidence_queries for downstream retrieval.
    """
    skill_dsl_bundle: dict[str, dict[str, Any]] = state.get("skill_dsl_bundle") or {}
    patient_facts: dict[str, Any] = state.get("patient_facts") or {}
    review_types: list[str] = state.get("review_types") or []

    if not review_types:
        return state

    all_findings: list[dict[str, Any]] = []
    missing_facts: list[str] = list(state.get("missing_facts") or [])
    missing_facts_raw: dict[str, list[str]] = dict(state.get("missing_facts_raw") or {})
    checked_facts: dict[str, str] = dict(state.get("checked_facts") or {})

    for review_type in review_types:
        dsl = skill_dsl_bundle.get(review_type) or {}
        rules = dsl.get("rules")
        if not isinstance(rules, list) or not rules:
            # No Skill rules for this review type — skip LLM reasoning
            continue

        # Build rule lookup table for metadata propagation
        rules_by_id = {str(r.get("rule_id", "")): r for r in rules if r.get("rule_id")}

        # Build a concise patient summary for the LLM context
        patient_summary = _build_patient_summary(patient_facts)
        review_label = _review_type_label(review_type)

        # 按 target_med_group 分组，再拆分大组
        groups = _group_rules_by_med_group(rules)
        split_groups = _split_large_groups(groups)

        if len(split_groups) <= 1:
            # 只有一组，不需要并行，直接调用（避免线程开销）
            try:
                findings, meta = _reason_one_group(
                    review_type, split_groups[0][1], patient_summary, review_label
                )
                state.setdefault("llm_events", []).append(meta)
                for finding in findings:
                    rm = rules_by_id.get(str(finding.get("rule_id", "")))
                    if _postprocess_finding(finding, review_type, patient_facts, rule_meta=rm):
                        all_findings.append(finding)
                    else:
                        _collect_non_emitting(finding, missing_facts, missing_facts_raw, checked_facts)
            except Exception as exc:
                state.setdefault("warnings", []).append(
                    {
                        "node": "run_skill_reasoning",
                        "message": f"skill_reasoning fallback for {review_type}: {type(exc).__name__}: {str(exc)[:200]}",
                    }
                )
                _run_legacy_fallback(
                    state,
                    review_type,
                    patient_facts,
                    reason=f"llm_exception:{type(exc).__name__}",
                )
        else:
            # 多组并行调用 LLM
            max_workers = min(4, len(split_groups))
            group_errors: list[str] = []
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(
                        _reason_one_group, review_type, group_rules,
                        patient_summary, review_label
                    ): group_name
                    for group_name, group_rules in split_groups
                }
                for future in as_completed(futures):
                    group_name = futures[future]
                    try:
                        findings, meta = future.result()
                        state.setdefault("llm_events", []).append(meta)
                        for finding in findings:
                            rm = rules_by_id.get(str(finding.get("rule_id", "")))
                            if _postprocess_finding(finding, review_type, patient_facts, rule_meta=rm):
                                all_findings.append(finding)
                            else:
                                _collect_non_emitting(finding, missing_facts, missing_facts_raw, checked_facts)
                    except Exception as exc:
                        group_errors.append(
                            f"{review_type}/{group_name}: {type(exc).__name__}: {str(exc)[:200]}"
                        )

            if group_errors:
                state.setdefault("warnings", []).extend(
                    {
                        "node": "run_skill_reasoning",
                        "message": f"skill_reasoning group failed: {e}",
                    }
                    for e in group_errors
                )

    if all_findings:
        state["findings"] = all_findings
    elif not state.get("findings"):
        # Neither LLM nor fallback produced findings
        _run_legacy_fallback_all(
            state,
            review_types,
            patient_facts,
            reason="llm_no_findings",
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


def _run_legacy_fallback(
    state: GraphState,
    review_type: str,
    patient_facts: dict[str, Any],
    *,
    reason: str = "fallback",
) -> int:
    """Fall back to the hardcoded rule engine for a single review_type."""
    fallback_count = 0
    try:
        from app.skills_runtime.rule_engine import run_rules

        skill_dsl_bundle = state.get("skill_dsl_bundle") or {}
        findings = run_rules(
            [review_type],
            patient_facts,
            False,
            skill_dsl_bundle=skill_dsl_bundle,
        )
        # Defensive: ensure every finding has review_type
        for f in findings:
            if not f.get("review_type"):
                f["review_type"] = review_type
        existing = state.get("findings") or []
        state["findings"] = existing + findings
        fallback_count = len(findings)
        _record_legacy_fallback_warning(
            state,
            review_type=review_type,
            reason=reason,
            fallback_finding_count=fallback_count,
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
) -> int:
    """Fall back to the hardcoded rule engine for all review_types."""
    fallback_count = 0
    try:
        from app.skills_runtime.rule_engine import run_rules

        skill_dsl_bundle = state.get("skill_dsl_bundle") or {}
        findings = run_rules(
            review_types,
            patient_facts,
            False,
            skill_dsl_bundle=skill_dsl_bundle,
        )
        # Defensive: warn and skip findings that lack review_type
        # (should not happen after M2 — run_rules now sets review_type)
        valid_findings = []
        for f in findings:
            if not f.get("review_type"):
                state.setdefault("warnings", []).append({
                    "node": "run_skill_reasoning",
                    "message": f"finding {f.get('finding_id', '?')} missing review_type in fallback_all, skipped",
                })
            else:
                valid_findings.append(f)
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
    return {
        "chief_complaint": patient_facts.get("chief_complaint") or "",
        "known_allergies": patient_facts.get("known_allergies") or "",
        "comorbidities": patient_facts.get("comorbidities") or [],
        "diagnoses": (profile.get("diagnoses") or [])[:20],
        "medication_names": (profile.get("medication_names") or [])[:20],
        "medication_lines": (profile.get("medication_lines") or [])[:30],
        "lab_lines": (profile.get("lab_lines") or [])[:20],
        "vital_lines": (profile.get("vital_lines") or [])[:10],
        "imaging_lines": (profile.get("imaging_lines") or [])[:10],
        "course_events": (profile.get("course_events") or [])[:15],
        "clinical_flags": patient_facts.get("clinical_flags") or {},
    }


def _review_type_label(review_type: str) -> str:
    labels = {
        "stroke_medication_review": "脑卒中用药点评",
        "pneumonia_medication_review": "肺炎用药点评",
        "ppi_medication_review": "PPI 用药点评",
        "antibiotic_medication_review": "抗菌药用药点评",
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
