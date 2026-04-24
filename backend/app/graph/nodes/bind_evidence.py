from __future__ import annotations

import re

from app.graph.domain_profile import DomainProfile
from app.graph.evidence_utils import is_valid_evidence_item
from app.graph.nodes.finding_postprocess import _apply_insufficient_template
from app.graph.state import GraphState
from app.qc_verifier import _actions as rule_actions
from app.qc_verifier.rule_gate import check_evidence_integrity
from app.tools.bind_evidence import bind_evidence


def _doc_title_key(value: str) -> str:
    text = " ".join(str(value or "").split()).lower()
    text = re.sub(r"\[[^\]]{0,40}发布\]", "", text)
    text = re.sub(r"（[^）]{0,40}发布）", "", text)
    text = re.sub(r"\d{4}年\d{1,2}月(?:\d{1,2}日)?", "", text)
    text = re.sub(r"\.(pdf|docx|doc|txt|md)$", "", text)
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", text)
    return text


def bind_evidence_node(state: GraphState) -> GraphState:
    flags = state.setdefault("flags", {})
    trace_by_finding = {
        str(item.get("finding_id")): item
        for item in (state.get("retrieval_trace") or [])
        if item.get("finding_id") is not None
    }

    dp_bundle = state.get("domain_profile_bundle") or {}

    for finding in state.get("findings", []):
        candidates = finding.pop("_evidence_candidates", [])
        evidence = bind_evidence(finding=finding, evidence_chunks=candidates)
        finding["evidence"] = evidence

        # Tag cross-domain KB evidence using domain profile
        review_type = finding.get("review_type", "")
        dp_dict = dp_bundle.get(review_type)
        if dp_dict:
            dp = DomainProfile.from_dict(dp_dict)
            if not dp.is_weak_filter():
                for ev in evidence:
                    if str(ev.get("source_scope") or "").lower() != "kb":
                        continue
                    quote = str(ev.get("quote_text") or ev.get("text") or "")
                    if dp.is_in_domain(quote) is False:
                        ev["_cross_domain"] = True

        trigger = finding.get("trigger_conditions")
        evidence_spans = []
        if isinstance(trigger, dict):
            evidence_spans = trigger.get("evidence_spans") or []
        has_kb_evidence = any(
            is_valid_evidence_item(item) and str(item.get("source_scope") or "").lower() == "kb"
            for item in evidence
        )
        trace_item = trace_by_finding.get(str(finding.get("finding_id"))) or {}
        kb_available_doc_count = int(trace_item.get("kb_available_doc_count") or 0)
        kb_selected_doc_count = len(
            {
                _doc_title_key(str(item.get("doc_title") or ""))
                for item in evidence
                if is_valid_evidence_item(item)
                and str(item.get("source_scope") or "").lower() == "kb"
                and _doc_title_key(str(item.get("doc_title") or ""))
            }
        )
        kb_scope = str((trace_item or {}).get("kb_scope") or "").lower()
        kb_candidate_count = int((trace_item or {}).get("kb_candidate_count") or 0)
        runtime_opts = state.get("runtime_options") or {}
        verdict = check_evidence_integrity(
            finding,
            evidence_spans,
            evidence,
            runtime_opts,
            kb_scope=kb_scope,
            kb_candidate_count=kb_candidate_count,
            kb_available_doc_count=kb_available_doc_count,
            kb_selected_doc_count=kb_selected_doc_count,
            has_kb_evidence=has_kb_evidence,
        )

        if verdict.action == rule_actions.SKIP_BINDING:
            continue
        if verdict.action == rule_actions.ANNOTATE_HAS_EVIDENCE_SPANS:
            finding["reasoning_path"] = verdict.reasoning_path
            continue
        if verdict.action == rule_actions.APPLY_INSUFFICIENT_TEMPLATE:
            _apply_insufficient_template(finding, verdict.reason or "信息不足", cause=verdict.cause or "evidence_missing")
            if verdict.warning:
                state.setdefault("warnings", []).append(verdict.warning)
            continue
        if verdict.action == rule_actions.HARD_BLOCK:
            finding["blocked"] = True
            flags["blocked"] = True
            continue
        if verdict.action == rule_actions.HARD_BLOCK_WITH_WARNING:
            finding["blocked"] = True
            flags["blocked"] = True
            if verdict.warning:
                state.setdefault("warnings", []).append(verdict.warning)
            continue
        if verdict.action == rule_actions.SOFT_DEGRADE_NO_KB:
            finding["reasoning_path"] = verdict.reasoning_path
            if finding.get("finding_type") in ("reasonable", "ok"):
                finding["finding_type"] = "insufficient"
            finding["risk_level"] = finding.get("risk_level") or "medium"
            continue
        if verdict.action == rule_actions.SOFT_DEGRADE_SOURCE_SINGLE:
            finding["reasoning_path"] = verdict.reasoning_path
            if finding.get("finding_type") in ("reasonable", "ok"):
                finding["finding_type"] = "insufficient"
            if str(finding.get("risk_level") or "").lower() == "low":
                finding["risk_level"] = "medium"

    return state
