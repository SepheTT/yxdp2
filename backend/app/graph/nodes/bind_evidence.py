from __future__ import annotations

import re

from app.graph.domain_profile import DomainProfile
from app.graph.evidence_utils import is_valid_evidence_item
from app.graph.nodes.finding_postprocess import _apply_insufficient_template
from app.graph.state import GraphState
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

        if finding.get("finding_type") == "insufficient_info":
            continue

        # Platform reasoning_units findings: checkpoint IS the rule basis,
        # KB evidence is supplementary, not a gate. Skip degradation logic.
        if finding.get("_source_unit"):
            continue

        if len(evidence) == 0:
            # Check evidence_spans from structured trigger_conditions
            trigger = finding.get("trigger_conditions")
            evidence_spans = []
            if isinstance(trigger, dict):
                evidence_spans = trigger.get("evidence_spans") or []

            if evidence_spans:
                # Has evidence_spans but no retrieval evidence_links —
                # keep original finding_type, just annotate.
                finding["reasoning_path"] = (
                    f"{finding.get('reasoning_path') or ''} "
                    "检索未命中知识库证据，已按病历内提取的证据段落保留结论。"
                ).strip()
            else:
                # Both evidence_spans AND evidence_links empty → degrade
                _apply_insufficient_template(finding, "无可验证证据（检索与病历均未命中）", cause="evidence_missing")
                state.setdefault("warnings", []).append(
                    {
                        "node": "bind_evidence",
                        "message": f"finding {finding.get('finding_id')} has no evidence_spans and no evidence_links — degraded to insufficient",
                    }
                )
            continue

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

        if not has_kb_evidence:
            kb_scope = str((trace_item or {}).get("kb_scope") or "").lower()
            kb_candidate_count = int((trace_item or {}).get("kb_candidate_count") or 0)
            if kb_scope in {"none", ""} or kb_candidate_count <= 0:
                runtime_opts = state.get("runtime_options") or {}
                if runtime_opts.get("strict_mode", True) and not runtime_opts.get("allow_case_only", False):
                    finding["blocked"] = True
                    flags["blocked"] = True
                    continue
                # Soft degrade: keep flow runnable without hard block
                finding["reasoning_path"] = (
                    f"{finding.get('reasoning_path') or ''} 当前运行未检索到可用知识库证据，已按病历证据输出待核验结论。"
                ).strip()
                if finding.get("finding_type") in ("reasonable", "ok"):
                    finding["finding_type"] = "insufficient"
                finding["risk_level"] = finding.get("risk_level") or "medium"
                continue

            finding["blocked"] = True
            flags["blocked"] = True
            state.setdefault("warnings", []).append(
                {
                    "node": "bind_evidence",
                    "message": f"finding {finding.get('finding_id')} missing kb evidence",
                }
            )
            continue

        if kb_available_doc_count >= 2 and kb_selected_doc_count < 2:
            finding["reasoning_path"] = (
                f"{finding.get('reasoning_path') or ''} 当前指南依据来源偏单一，需补充至少2份不同指南文献后再定性。"
            ).strip()
            if finding.get("finding_type") in ("reasonable", "ok"):
                finding["finding_type"] = "insufficient"
            if str(finding.get("risk_level") or "").lower() == "low":
                finding["risk_level"] = "medium"

    return state
