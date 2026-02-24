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

from app.graph.state import GraphState

logger = logging.getLogger(__name__)

AGGREGATOR_VERSION = "v2.1.0"


def _has_evidence(finding: dict[str, Any]) -> bool:
    """Check if a finding has any form of evidence (links or spans)."""
    if finding.get("evidence"):
        return True
    trigger = finding.get("trigger_conditions")
    if isinstance(trigger, dict):
        spans = trigger.get("evidence_spans") or []
        if spans:
            return True
    return False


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
        """Extract dedupe_key from structured trigger or fallback to rule_id."""
        trigger = f.get("trigger_conditions")
        if isinstance(trigger, dict):
            return trigger.get("dedupe_key", "") or f.get("rule_id", "")
        return f.get("rule_id", "")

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
    for bucket_name in ("issue", "needs_plan"):
        kept: list[dict[str, Any]] = []
        for finding in sections[bucket_name]:
            if _has_evidence(finding):
                kept.append(finding)
            else:
                _add_missing_fact(sections["insufficient"], finding)
        sections[bucket_name] = kept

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
    sections["issue"] = sections["issue"][:3]
    sections["needs_plan"] = sections["needs_plan"][:5]
    sections["insufficient"] = sections["insufficient"][:5]
    # ok: no cap needed (only counted)

    state["report_sections"] = sections
    state["aggregator_version"] = AGGREGATOR_VERSION
    # Keep full findings list for audit
    state["findings"] = findings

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
        "missing_fact": missing[:60],
        "conclusion": (finding.get("conclusion") or missing)[:80],
        "target_medication": finding.get("target_medication"),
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
