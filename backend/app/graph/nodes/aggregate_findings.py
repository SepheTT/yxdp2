"""Phase 5: Aggregate Findings — sort judgments into 4 fixed report sections.

Post-processes LLM judgments to:
1. Sort into 4 buckets: issue, needs_plan, insufficient, ok
2. Deduplicate by dedupe_key within each bucket
3. Apply hard caps per bucket
4. Add missing_info from gating phase
"""
from __future__ import annotations

import logging
from typing import Any

from app.graph.evidence_utils import has_valid_case_and_kb, is_valid_evidence_item
from app.graph.nodes.finding_postprocess import _sanitize_strong_issue_wording, sync_finding_surface_with_type
from app.graph.state import GraphState
from app.schemas.reviews import AggregatedFindingItem

logger = logging.getLogger(__name__)

AGGREGATOR_VERSION = "v2.3.1"

_MEDICATION_ALIASES: dict[str, list[str]] = {
    "阿司匹林": ["阿司匹林", "拜阿司匹林", "aspirin"],
    "氯吡格雷": ["氯吡格雷", "波立维", "clopidogrel"],
    "替格瑞洛": ["替格瑞洛", "ticagrelor"],
    "替罗非班": ["替罗非班", "tirofiban"],
    "瑞舒伐他汀": ["瑞舒伐他汀", "瑞舒伐他汀钙", "rosuvastatin"],
    "阿托伐他汀": ["阿托伐他汀", "阿托伐他汀钙", "atorvastatin"],
    "依洛尤单抗": ["依洛尤单抗", "evolocumab", "pcsk9"],
    "奥美拉唑": ["奥美拉唑", "omeprazole", "ppi"],
    "泮托拉唑": ["泮托拉唑", "pantoprazole", "ppi"],
    "艾司奥美拉唑": ["艾司奥美拉唑", "esomeprazole", "ppi"],
    "银杏叶提取物": ["银杏叶提取物", "银杏", "ginkgo"],
}
_ALIAS_TO_CANONICAL = {
    alias.lower(): canonical
    for canonical, aliases in _MEDICATION_ALIASES.items()
    for alias in aliases
}


def _payload_unit_lineage(finding: dict[str, Any]) -> dict[str, Any]:
    payload = finding.get("payload_json")
    if not isinstance(payload, dict):
        return {}
    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        return {}
    lineage = metadata.get("unit_lineage")
    return lineage if isinstance(lineage, dict) else {}


def _validate_aggregated(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """P1-1: Validate + fill defaults via Pydantic before persistence."""
    validated = []
    for f in findings:
        try:
            normalized = dict(f)
            payload_lineage = _payload_unit_lineage(normalized)
            if not normalized.get("source_unit") and normalized.get("_source_unit"):
                normalized["source_unit"] = normalized.get("_source_unit")
            if normalized.get("source_unit_idx") is None and normalized.get("_source_unit_idx") is not None:
                normalized["source_unit_idx"] = normalized.get("_source_unit_idx")
            if not normalized.get("source_unit") and payload_lineage.get("unit_id"):
                normalized["source_unit"] = payload_lineage.get("unit_id")
            if normalized.get("source_unit_idx") is None and payload_lineage.get("unit_idx") is not None:
                normalized["source_unit_idx"] = payload_lineage.get("unit_idx")
            if not normalized.get("checkpoint_id") and normalized.get("_checkpoint_id"):
                normalized["checkpoint_id"] = normalized.get("_checkpoint_id")
            if not normalized.get("checkpoint_severity") and normalized.get("_checkpoint_severity"):
                normalized["checkpoint_severity"] = normalized.get("_checkpoint_severity")
            if not str(normalized.get("rule_id") or "").strip() and normalized.get("checkpoint_id"):
                normalized["rule_id"] = str(normalized.get("checkpoint_id") or "").strip()
            if not str(normalized.get("title") or "").strip():
                source_unit = str(normalized.get("source_unit") or "").strip()
                checkpoint_id = str(normalized.get("checkpoint_id") or "").strip()
                trigger = normalized.get("trigger_conditions")
                if source_unit and checkpoint_id and trigger:
                    normalized["title"] = f"{source_unit} / {checkpoint_id}"
                elif source_unit and checkpoint_id:
                    normalized["title"] = f"{source_unit} / {checkpoint_id}"
                elif source_unit:
                    normalized["title"] = source_unit
                elif checkpoint_id:
                    normalized["title"] = checkpoint_id
            item = AggregatedFindingItem.model_validate(normalized)
            validated.append(item.model_dump())
        except Exception as e:
            logger.warning("Aggregated finding validation failed for %s: %s", f.get("finding_id"), e)
            f["_validation_failed"] = True
            validated.append(f)
    return validated


def _has_evidence(finding: dict[str, Any]) -> bool:
    """Only verified evidence (post-bind). NOT LLM claims (evidence_spans).

    Checks both runtime ``evidence`` and DB-read ``evidence_links``,
    using unified ``is_valid_evidence_item`` for both paths.
    """
    for item in finding.get("evidence") or []:
        if is_valid_evidence_item(item):
            return True
    for item in finding.get("evidence_links") or []:
        if is_valid_evidence_item(item):
            return True
    return False


def _is_suppressed_by_rule_gate(finding: dict[str, Any]) -> bool:
    """Rule-gate suppressed findings stay in raw audit data but not report buckets."""
    return (
        finding.get("_suppressed_by_rule_gate") is True
        or finding.get("suppressed_by_rule_gate") is True
    )


def _contract_audit_fields(state: GraphState) -> dict[str, str]:
    facts_contract_id = str(state.get("facts_contract_id") or "").strip()
    if not facts_contract_id:
        return {}
    return {
        "catalog_id_at_run": str(state.get("catalog_id") or "").strip(),
        "catalog_version_at_run": str(state.get("catalog_version") or "").strip(),
        "catalog_hash_at_run": str(state.get("catalog_hash") or "").strip(),
        "facts_contract_id_at_run": facts_contract_id,
        "report_template_id_at_run": str(state.get("report_template_id") or "").strip(),
    }


def _apply_contract_audit_fields(state: GraphState, finding: dict[str, Any]) -> None:
    audit_fields = _contract_audit_fields(state)
    if not audit_fields:
        return
    for key, value in audit_fields.items():
        if value and not str(finding.get(key) or "").strip():
            finding[key] = value


def _extract_primary_target_medication(finding: dict[str, Any]) -> str:
    value = str(finding.get("target_medication") or "").strip()
    if value:
        return value

    trigger = finding.get("trigger_conditions")
    if isinstance(trigger, dict):
        meds = trigger.get("target_medications") or []
        if isinstance(meds, list):
            for med in meds:
                token = str(med or "").strip()
                if token:
                    return token
        text = str(trigger.get("target_medication_text") or "").strip()
        if text:
            return text
    return ""


def _canonicalize_medication(value: str) -> str:
    token = " ".join(str(value or "").split()).strip()
    if not token:
        return ""
    return _ALIAS_TO_CANONICAL.get(token.lower(), token)


def _conflict_key(finding: dict[str, Any]) -> str:
    """Conflict key = patient + review_type + target + dedupe/facts token."""
    target = _canonicalize_medication(_extract_primary_target_medication(finding))
    if not target:
        return ""

    trigger = finding.get("trigger_conditions")
    token = ""
    if isinstance(trigger, dict):
        token = str(
            trigger.get("dedupe_key")
            or trigger.get("facts_id")
            or trigger.get("rule_id")
            or ""
        ).strip()
    if not token:
        token = str(finding.get("rule_id") or "").strip()
    if not token:
        return ""

    review_type = str(finding.get("review_type") or "").strip()
    patient_id = str(finding.get("patient_id") or "").strip()
    if not patient_id:
        finding_id = str(finding.get("finding_id") or "").strip()
        patient_id = finding_id.split("::", 1)[0] if "::" in finding_id else ""
    if not patient_id:
        return ""
    return f"{patient_id}|{review_type}|{target}|{token}"


def _has_case_and_kb_evidence(finding: dict[str, Any]) -> tuple[bool, bool]:
    """Delegate to shared helper (excludes cross-domain KB)."""
    return has_valid_case_and_kb(finding)


def _degrade_issue_high_without_dual_evidence(finding: dict[str, Any]) -> str | None:
    """Backward-compat wrapper — delegates to layered _apply_evidence_gate."""
    return _apply_evidence_gate(finding)


def _apply_evidence_gate(finding: dict[str, Any]) -> str | None:
    """Layered evidence gate for all finding types.

    Returns a reason string if the finding was downgraded, None otherwise.

    Gate tiers:
    - issue/high: requires medication + case + kb → needs_plan/medium
    - issue/medium: requires case + kb → needs_plan/medium
    - issue/low: requires case or kb → needs_plan/low
    - needs_plan/*: requires case → insufficient
    """
    ft = str(finding.get("finding_type") or "").lower()
    rl = str(finding.get("risk_level") or "").lower()
    has_case, has_kb = _has_case_and_kb_evidence(finding)

    if ft == "issue":
        if rl == "high":
            medication = _canonicalize_medication(_extract_primary_target_medication(finding))
            if medication and has_case and has_kb:
                return None
            reason_parts: list[str] = []
            if not medication:
                reason_parts.append("缺少明确目标用药")
            if not has_case or not has_kb:
                reason_parts.append("缺少病历/指南双源证据")
            reason = "；".join(reason_parts) or "证据链不足"
            finding["finding_type"] = "needs_plan"
            finding["risk_level"] = "medium"
            note = f" 高风险门槛降级：{reason}。"
            finding["reasoning_path"] = f"{finding.get('reasoning_path') or ''}{note}".strip()
            if not str(finding.get("recommendation") or "").strip():
                finding["recommendation"] = "请补充直接病历证据与指南证据后再做高风险定性。"
            _sanitize_strong_issue_wording(finding)
            return reason

        elif rl == "medium":
            if has_case and has_kb:
                return None
            reason_parts_m: list[str] = []
            if not has_case:
                reason_parts_m.append("缺少病历证据")
            if not has_kb:
                reason_parts_m.append("缺少指南证据")
            reason = "；".join(reason_parts_m) or "缺少双源证据"
            finding["finding_type"] = "needs_plan"
            finding["risk_level"] = "medium"
            note = f" 中风险门槛降级：{reason}。"
            finding["reasoning_path"] = f"{finding.get('reasoning_path') or ''}{note}".strip()
            _sanitize_strong_issue_wording(finding)
            return reason

        else:  # low or unspecified
            if has_case or has_kb:
                return None
            reason = "缺少任何有效证据"
            finding["finding_type"] = "needs_plan"
            finding["risk_level"] = rl or "low"
            note = f" 低风险门槛降级：{reason}。"
            finding["reasoning_path"] = f"{finding.get('reasoning_path') or ''}{note}".strip()
            _sanitize_strong_issue_wording(finding)
            return reason

    elif ft == "needs_plan":
        if has_case:
            return None
        reason = "needs_plan缺少病历证据"
        finding["finding_type"] = "insufficient"
        finding["risk_level"] = "low"
        note = f" 证据门槛降级：{reason}。"
        finding["reasoning_path"] = f"{finding.get('reasoning_path') or ''}{note}".strip()
        return reason

    return None


def _resolve_cross_bucket_conflicts(
    *,
    issue_list: list[dict[str, Any]],
    needs_plan_list: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Resolve cross-bucket conflicts for the same med+dedupe scope."""
    bucket_rank = {"issue": 0, "needs_plan": 1}

    def _score(bucket: str, finding: dict[str, Any]) -> tuple[int, int, float]:
        return (
            bucket_rank.get(bucket, 9),
            _risk_priority(str(finding.get("risk_level") or "").lower()),
            -float(finding.get("confidence_score") or 0.0),
        )

    winners: dict[str, tuple[str, dict[str, Any]]] = {}
    all_candidates: list[tuple[str, dict[str, Any]]] = [("issue", item) for item in issue_list] + [
        ("needs_plan", item) for item in needs_plan_list
    ]

    for bucket, finding in all_candidates:
        key = _conflict_key(finding)
        if not key:
            continue
        existing = winners.get(key)
        if existing is None:
            winners[key] = (bucket, finding)
            continue
        if _score(bucket, finding) < _score(existing[0], existing[1]):
            winners[key] = (bucket, finding)

    def _keep(bucket: str, finding: dict[str, Any]) -> bool:
        key = _conflict_key(finding)
        if not key:
            return True
        winner = winners.get(key)
        return bool(winner and winner[1] is finding and winner[0] == bucket)

    filtered_issue: list[dict[str, Any]] = []
    filtered_needs_plan: list[dict[str, Any]] = []
    for item in issue_list:
        if _keep("issue", item):
            filtered_issue.append(item)
            continue
        key = _conflict_key(item)
        winner_bucket, winner_item = winners[key]
        merged_from = winner_item.setdefault("merged_from", [])
        drop_id = str(item.get("finding_id") or "")
        if drop_id and drop_id not in merged_from:
            merged_from.append(drop_id)
        warnings.append(
            {
                "node": "aggregate_findings",
                "type": "cross_bucket_conflict_resolved",
                "kept_finding_id": winner_item.get("finding_id"),
                "dropped_finding_id": item.get("finding_id"),
                "conflict_key": key,
                "kept_bucket": winner_bucket,
                "dropped_bucket": "issue",
                "reason": "same patient+review_type+medication+dedupe scope, higher priority kept",
            }
        )

    for item in needs_plan_list:
        if _keep("needs_plan", item):
            filtered_needs_plan.append(item)
            continue
        key = _conflict_key(item)
        winner_bucket, winner_item = winners[key]
        merged_from = winner_item.setdefault("merged_from", [])
        drop_id = str(item.get("finding_id") or "")
        if drop_id and drop_id not in merged_from:
            merged_from.append(drop_id)
        warnings.append(
            {
                "node": "aggregate_findings",
                "type": "cross_bucket_conflict_resolved",
                "kept_finding_id": winner_item.get("finding_id"),
                "dropped_finding_id": item.get("finding_id"),
                "conflict_key": key,
                "kept_bucket": winner_bucket,
                "dropped_bucket": "needs_plan",
                "reason": "same patient+review_type+medication+dedupe scope, higher priority kept",
            }
        )

    return filtered_issue, filtered_needs_plan


def aggregate_findings(state: GraphState) -> GraphState:
    """Sort judgments into 4 fixed report sections.

    Reads:
        state["findings"] — raw judgments from skill_reasoning (post-processed)
        state["gating_missing_info"] — missing info from gating phase

    Writes:
        state["findings"] — all judgments (for debug/audit)
        state["report_sections"] — 4-bucket structured output
    """
    findings: list[dict[str, Any]] = state.get("findings") or []
    gating_missing_info: list[str] = state.get("gating_missing_info") or []
    runtime_opts = state.get("runtime_options") or {}
    strict_high_risk_gate = bool(runtime_opts.get("strict_high_risk_gate", True))
    cross_bucket_dedup = bool(runtime_opts.get("cross_bucket_dedup", True))

    # Initialize 4 buckets (new enum: issue/needs_plan/insufficient/ok)
    sections: dict[str, list[dict[str, Any]]] = {
        "issue": [],           # 🔴 max 3
        "needs_plan": [],      # 🟠 max 5
        "insufficient": [],    # 🟡 max 5 (simple strings)
        "ok": [],              # ✅ count only
    }
    seen_dedupe: dict[str, dict[str, Any]] = {
        "issue": {}, "needs_plan": {},
    }

    def _get_dedupe_key(f: dict[str, Any]) -> str:
        """Extract a patient-scoped dedupe key for one report bucket."""
        dk = f.get("dedupe_key", "")
        if not dk:
            trigger = f.get("trigger_conditions")
            if isinstance(trigger, dict):
                dk = trigger.get("dedupe_key", "") or f.get("rule_id", "")
            elif isinstance(trigger, list) and trigger and isinstance(trigger[0], dict):
                dk = str(trigger[0].get("checkpoint_id") or "")
            else:
                dk = f.get("rule_id", "")
        if not dk:
            return ""
        patient_id = str(f.get("patient_id") or "").strip()
        if not patient_id:
            finding_id = str(f.get("finding_id") or "").strip()
            patient_id = finding_id.split("::", 1)[0] if "::" in finding_id else ""
        return f"{patient_id}|{dk}" if patient_id else str(dk)

    def _merge_into(existing: dict[str, Any], incoming: dict[str, Any]) -> None:
        """Merge incoming finding into existing one (best-of strategy)."""
        # risk_level: take highest
        _rl_order = {"high": 0, "medium": 1, "low": 2}
        existing_rl = _rl_order.get(existing.get("risk_level", "low"), 2)
        incoming_rl = _rl_order.get(incoming.get("risk_level", "low"), 2)
        if incoming_rl < existing_rl:
            existing["risk_level"] = incoming.get("risk_level")

        # evidence_spans: merge and dedupe (cap at 3)
        e_trigger = existing.get("trigger_conditions")
        i_trigger = incoming.get("trigger_conditions")
        if isinstance(e_trigger, dict) and isinstance(i_trigger, dict):
            e_spans = e_trigger.get("evidence_spans") or []
            i_spans = i_trigger.get("evidence_spans") or []
            seen_quotes: set[str] = {s.get("quote", "") for s in e_spans}
            for span in i_spans:
                if span.get("quote", "") not in seen_quotes and len(e_spans) < 3:
                    e_spans.append(span)
                    seen_quotes.add(span.get("quote", ""))
            e_trigger["evidence_spans"] = e_spans

        # recommendation: merge as bullet list (cap at 3)
        e_rec = (existing.get("recommendation") or "").strip()
        i_rec = (incoming.get("recommendation") or "").strip()
        if i_rec and i_rec not in e_rec:
            bullets = [b.strip() for b in e_rec.split("\n") if b.strip()] if e_rec else []
            if len(bullets) < 3:
                bullets.append(i_rec)
                existing["recommendation"] = "\n".join(bullets)

    # Step 1: Sort + dedupe (evidence-agnostic — dedupe BEFORE evidence check)
    for finding in findings:
        if _is_suppressed_by_rule_gate(finding):
            continue

        ft = finding.get("finding_type", "insufficient")

        if ft == "issue":
            dk = _get_dedupe_key(finding)
            if dk and dk in seen_dedupe["issue"]:
                _merge_into(seen_dedupe["issue"][dk], finding)
            else:
                sections["issue"].append(finding)
                if dk:
                    seen_dedupe["issue"][dk] = finding

        elif ft == "needs_plan":
            dk = _get_dedupe_key(finding)
            if dk and dk in seen_dedupe["needs_plan"]:
                _merge_into(seen_dedupe["needs_plan"][dk], finding)
            else:
                sections["needs_plan"].append(finding)
                if dk:
                    seen_dedupe["needs_plan"][dk] = finding

        elif ft == "insufficient":
            _add_missing_fact(sections["insufficient"], finding)

        elif ft == "ok":
            sections["ok"].append(finding)

        else:
            _add_missing_fact(sections["insufficient"], finding)

    # Step 1b: Post-dedupe evidence check — demote without evidence to insufficient
    # Platform reasoning_units findings: checkpoints ARE the rule basis, skip evidence gate
    for bucket_name in ("issue", "needs_plan"):
        kept: list[dict[str, Any]] = []
        for finding in sections[bucket_name]:
            if finding.get("_source_unit"):
                kept.append(finding)  # platform findings: checkpoint = evidence basis
            elif _has_evidence(finding):
                kept.append(finding)
            else:
                _add_missing_fact(sections["insufficient"], finding)
        sections[bucket_name] = kept

    # Step 1c: Deferred degradation from postprocess tags
    for bucket_name in ("issue", "needs_plan"):
        kept2: list[dict[str, Any]] = []
        for finding in sections[bucket_name]:
            if finding.get("_source_unit"):
                kept2.append(finding)  # platform findings bypass postprocess tags
                continue
            if finding.get("_no_target_med") and not _has_evidence(finding):
                _add_missing_fact(sections["insufficient"], finding)
                continue
            if finding.get("_insufficient_indicator") and not _has_evidence(finding):
                _add_missing_fact(sections["insufficient"], finding)
                continue
            kept2.append(finding)
        sections[bucket_name] = kept2

    # Step 1d: Layered evidence gate — two independent switches (truth table §22.1):
    #   strict_high_risk_gate (runtime) → controls issue/high
    #   STRICT_EVIDENCE_GATE  (env)     → controls issue/medium-low + needs_plan
    from app.core.config import get_settings
    _env_gate = get_settings().strict_evidence_gate

    # Phase 1d-a: needs_plan gate (controlled by STRICT_EVIDENCE_GATE only)
    if _env_gate:
        kept3b: list[dict[str, Any]] = []
        for finding in sections["needs_plan"]:
            if finding.get("_source_unit"):
                kept3b.append(finding)  # platform findings bypass evidence gate
                continue
            reason = _apply_evidence_gate(finding)
            if reason:
                sections["insufficient"].append(finding)
                state.setdefault("warnings", []).append(
                    {
                        "node": "aggregate_findings",
                        "type": "evidence_gate_downgraded",
                        "finding_id": finding.get("finding_id"),
                        "original_type": "needs_plan",
                        "new_type": "insufficient",
                        "reason": reason,
                    }
                )
                continue
            kept3b.append(finding)
        sections["needs_plan"] = kept3b

    # Rebuild needs_plan dedupe map before 1d-b.
    # Steps 1b, 1c, 1d-a may have removed findings from sections["needs_plan"]
    # without cleaning seen_dedupe, so stale refs could cause silent merge-into-void.
    seen_dedupe["needs_plan"] = {}
    for f in sections["needs_plan"]:
        dk = _get_dedupe_key(f)
        if dk:
            seen_dedupe["needs_plan"][dk] = f

    # Phase 1d-b: issue findings — per-tier switch, chain downgrade before dedupe
    kept3: list[dict[str, Any]] = []
    for finding in sections["issue"]:
        if finding.get("_source_unit"):
            kept3.append(finding)  # platform findings bypass evidence gate
            continue

        rl = str(finding.get("risk_level") or "").lower()
        tier_enabled = strict_high_risk_gate if rl == "high" else _env_gate

        if not tier_enabled:
            kept3.append(finding)
            continue

        reason = _apply_evidence_gate(finding)
        if not reason:
            kept3.append(finding)
            continue

        target_bucket = str(finding.get("finding_type") or "needs_plan")

        # Record first downgrade warning
        state.setdefault("warnings", []).append(
            {
                "node": "aggregate_findings",
                "type": "evidence_gate_downgraded",
                "finding_id": finding.get("finding_id"),
                "original_type": "issue",
                "new_type": target_bucket,
                "reason": reason,
            }
        )

        if target_bucket == "insufficient":
            sections["insufficient"].append(finding)
            continue

        # Chain downgrade: run needs_plan gate (controlled by _env_gate)
        if _env_gate:
            np_reason = _apply_evidence_gate(finding)
            if np_reason:
                sections["insufficient"].append(finding)
                state.setdefault("warnings", []).append(
                    {
                        "node": "aggregate_findings",
                        "type": "evidence_gate_downgraded",
                        "finding_id": finding.get("finding_id"),
                        "original_type": "needs_plan",
                        "new_type": "insufficient",
                        "reason": np_reason,
                    }
                )
                continue

        # Passed all gates — dedupe-aware insertion into needs_plan
        dk = _get_dedupe_key(finding)
        if dk and dk in seen_dedupe["needs_plan"]:
            _merge_into(seen_dedupe["needs_plan"][dk], finding)
        else:
            sections["needs_plan"].append(finding)
            if dk:
                seen_dedupe["needs_plan"][dk] = finding

    sections["issue"] = kept3

    # Step 1e: Cross-bucket conflict resolution
    if cross_bucket_dedup:
        sections["issue"], sections["needs_plan"] = _resolve_cross_bucket_conflicts(
            issue_list=sections["issue"],
            needs_plan_list=sections["needs_plan"],
            warnings=state.setdefault("warnings", []),
        )

    # Step 1f: Source-balance observability for issue findings
    if sections["issue"]:
        for finding in sections["issue"]:
            has_case, has_kb = _has_case_and_kb_evidence(finding)
            if has_case and has_kb:
                continue
            missing_parts: list[str] = []
            if not has_case:
                missing_parts.append("case")
            if not has_kb:
                missing_parts.append("kb")
            state.setdefault("warnings", []).append(
                {
                    "node": "aggregate_findings",
                    "type": "issue_without_dual_source",
                    "finding_id": finding.get("finding_id"),
                    "missing_source": ",".join(missing_parts),
                    "reason": "issue finding missing dual-source evidence anchor",
                }
            )

    # Step 2: Add gating missing info
    for info in gating_missing_info:
        info_text = info.strip()
        if info_text and not _duplicate_missing_fact(sections["insufficient"], info_text):
            sections["insufficient"].append({
                "rule_id": "gating_missing_info",
                "missing_fact": info_text[:60],
                "conclusion": f"缺失关键信息：{info_text[:50]}",
            })

    # Step 3: Sort by severity within each bucket
    sections["issue"].sort(
        key=lambda f: (_risk_priority(f.get("risk_level", "")), -f.get("confidence_score", 0.5))
    )
    sections["needs_plan"].sort(
        key=lambda f: (_risk_priority(f.get("risk_level", "")), -f.get("confidence_score", 0.5))
    )

    # Step 4: Apply hard caps
    sections["issue"] = sections["issue"][:5]
    sections["needs_plan"] = sections["needs_plan"][:7]
    sections["insufficient"] = sections["insufficient"][:8]
    # ok: no cap needed (only counted)

    for bucket_name in ("issue", "needs_plan", "insufficient", "ok"):
        for finding in sections[bucket_name]:
            _apply_contract_audit_fields(state, finding)
            sync_finding_surface_with_type(finding)

    state["report_sections"] = sections
    state["aggregator_version"] = AGGREGATOR_VERSION
    # Keep full findings list for audit (raw)
    state["findings"] = findings
    # Dual-track: aggregated findings for report/persistence
    aggregated: list[dict[str, Any]] = []
    for bucket_name in ("issue", "needs_plan", "insufficient", "ok"):
        aggregated.extend(sections[bucket_name])
    state["aggregated_findings"] = _validate_aggregated(aggregated)

    total_actionable = len(sections["issue"]) + len(sections["needs_plan"])
    logger.info(
        "Aggregated (v%s): %d raw → 🔴%d 🟠%d 🟡%d ✅%d (actionable=%d)",
        AGGREGATOR_VERSION,
        len(findings),
        len(sections["issue"]),
        len(sections["needs_plan"]),
        len(sections["insufficient"]),
        len(sections["ok"]),
        total_actionable,
    )

    return state


def _add_missing_fact(bucket: list[dict[str, Any]], finding: dict[str, Any]) -> None:
    """Extract missing_fact from a finding and add to the missing_facts bucket."""
    missing = (finding.get("missing_fact") or "").strip()
    if not missing:
        # Try to derive from conclusion or recommendation
        conclusion = (finding.get("conclusion") or "").strip()
        if "缺" in conclusion or "未" in conclusion or "不明" in conclusion:
            missing = conclusion[:60]
        else:
            rec = (finding.get("recommendation") or "").strip()
            if rec:
                missing = rec[:60]

    if not missing:
        return

    # Dedup
    if _duplicate_missing_fact(bucket, missing):
        return

    bucket.append({
        "rule_id": finding.get("rule_id", ""),
        "finding_id": finding.get("finding_id", ""),
        "finding_type": "insufficient",
        "risk_level": "low",
        "missing_fact": missing[:60],
        "conclusion": (finding.get("conclusion") or missing)[:80],
        "target_medication": finding.get("target_medication"),
        "reasoning_path": f"缺失关键信息：{missing[:50]}",
        "recommendation": "请补充完整病历关键信息后重新运行分析。",
        "trigger_conditions": finding.get("trigger_conditions") or {},
        "evidence": [],
        "blocked": False,
        "confidence_score": 0.0,
    })


def _duplicate_missing_fact(bucket: list[dict[str, Any]], text: str) -> bool:
    """Check if a similar missing fact already exists."""
    text_lower = text.lower().strip()
    for item in bucket:
        existing = (item.get("missing_fact") or "").lower().strip()
        if existing and (text_lower in existing or existing in text_lower):
            return True
    return False


def _risk_priority(rl: str) -> int:
    return {"high": 0, "medium": 1, "low": 2}.get(rl, 3)
