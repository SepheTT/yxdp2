from __future__ import annotations

import re

from app.graph.routers import compute_final_outcome
from app.graph.state import GraphState
from app.llm.integration import llm_generate_report

RISK_ORDER = {"low": 1, "medium": 2, "high": 3}
_LLM_FAILURE_CODES = {
    "llm_call_failed",
    "llm_provider_insufficient_balance",
    "llm_provider_invalid_response",
    "llm_provider_missing_choices",
    "llm_output_parse_failed",
}


def _sanitize_summary(value: str | None) -> str:
    text = str(value or "")
    text = re.sub(r"<think>[\s\S]*?</think>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"</?think>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"^\s*```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text)
    return " ".join(text.split()).strip()


_FINDING_TYPE_CANONICAL = {
    "issue": "issue", "unreasonable": "issue",
    "needs_plan": "needs_plan", "to_verify": "insufficient",
    "ok": "ok", "reasonable": "ok",
    "insufficient": "insufficient", "insufficient_info": "insufficient",
}


def _extract_medication_name(finding: dict) -> str:
    target = str(finding.get("target_medication") or "").strip()
    if target:
        return target
    trigger = finding.get("trigger_conditions")
    # New dict format
    if isinstance(trigger, dict):
        meds = trigger.get("target_medications") or []
        if meds:
            return str(meds[0]).strip()
        med_text = trigger.get("target_medication_text", "")
        if med_text:
            return str(med_text).strip()
        return ""
    # Legacy array format
    for item in (trigger or []):
        text = str(item or "")
        match = re.search(r"(?:病历用药|用药)\s*[=:：]\s*([^\s；;，,]+)", text)
        if match:
            return match.group(1).strip()
    return ""


def _fallback_summary(findings: list[dict]) -> str:
    if not findings:
        return "未生成有效结论。"

    counts = {"issue": 0, "needs_plan": 0, "ok": 0, "insufficient": 0}
    for item in findings:
        key = _FINDING_TYPE_CANONICAL.get(str(item.get("finding_type") or ""), "insufficient")
        counts[key] += 1

    focus_medications: list[str] = []
    for item in findings:
        canonical = _FINDING_TYPE_CANONICAL.get(str(item.get("finding_type") or ""), "")
        if canonical not in {"issue", "needs_plan"}:
            continue
        med = _extract_medication_name(item)
        if not med or med in focus_medications:
            continue
        focus_medications.append(med)
        if len(focus_medications) >= 4:
            break

    med_text = f"重点复核用药：{', '.join(focus_medications)}。" if focus_medications else ""
    return (
        f"已生成 {len(findings)} 条结构化结论：合理 {counts['ok']} 条，"
        f"问题 {counts['issue']} 条，待完善 {counts['needs_plan']} 条。{med_text}".strip()
    )


def _summary_count_signature(summary: str) -> dict[str, int]:
    """Extract bucket counts from an LLM summary when present.

    The report prompt usually uses one of these phrasings:
    - 合理 X 条，不合理 Y 条，待核验 Z 条
    - 合理 X 条，问题 Y 条，待完善 Z 条
    """
    text = str(summary or "")
    result: dict[str, int] = {}

    patterns = {
        "ok": [r"(?<!不)合理\s*(\d+)\s*条"],
        "issue": [r"不合理\s*(\d+)\s*条", r"问题\s*(\d+)\s*条"],
        "needs_plan": [r"待核验\s*(\d+)\s*条", r"待完善\s*(\d+)\s*条"],
        "insufficient": [r"信息不足\s*(\d+)\s*条"],
    }
    for key, regexes in patterns.items():
        for pattern in regexes:
            match = re.search(pattern, text)
            if match:
                result[key] = int(match.group(1))
                break
    return result


def _summary_conflicts_with_findings(summary: str, findings: list[dict]) -> bool:
    parsed = _summary_count_signature(summary)
    if not parsed:
        return False

    actual = {"issue": 0, "needs_plan": 0, "ok": 0, "insufficient": 0}
    for item in findings:
        key = _FINDING_TYPE_CANONICAL.get(str(item.get("finding_type") or ""), "insufficient")
        actual[key] += 1

    for key, value in parsed.items():
        if actual.get(key, 0) != value:
            return True
    return False


def _fallback_overall_risk(findings: list[dict], blocked: bool) -> str:
    if blocked:
        return "high"
    level = "low"
    for item in findings:
        risk = str(item.get("risk_level") or "").lower()
        if risk not in RISK_ORDER:
            continue
        if RISK_ORDER[risk] > RISK_ORDER[level]:
            level = risk
    return level


def _llm_failure_diagnostics(state: GraphState) -> list[dict]:
    diagnostics = state.get("runtime_diagnostics") or []
    result: list[dict] = []
    for item in diagnostics:
        if not isinstance(item, dict):
            continue
        if str(item.get("code") or "") in _LLM_FAILURE_CODES:
            result.append(item)
    return result


def _is_chart_qc_report_state(state: GraphState) -> bool:
    capability_type = str(
        state.get("current_capability_type")
        or state.get("capability_type")
        or (state.get("current_case_skill_run") or {}).get("capability_type")
        or ""
    ).strip()
    if capability_type == "chart_qc":
        return True

    review_types = state.get("review_types") or []
    return any(str(item or "").strip() in {"chart_qc", "chart_qc_case_review"} for item in review_types)


def generate_report(state: GraphState) -> GraphState:
    findings = state.get("findings", [])
    report_sections = state.get("report_sections")
    platform_document_outputs = state.get("platform_document_outputs") or []
    blocked = bool(state.get("flags", {}).get("blocked", False))
    final_outcome = compute_final_outcome(state)
    llm_failure_diagnostics = _llm_failure_diagnostics(state)

    # If aggregate_findings produced report_sections, filter findings for LLM
    if report_sections:
        # Only send actionable findings to the LLM (not bulk insufficient)
        llm_findings = (
            report_sections.get("issue", [])
            + report_sections.get("needs_plan", [])
            + report_sections.get("ok", [])
        )
        if llm_findings:
            findings = llm_findings

    # Don't fallback if platform document outputs exist (summary/education skills)
    has_platform_docs = bool(platform_document_outputs)
    if llm_failure_diagnostics and not blocked:
        final_outcome = "insufficient_info"
    elif not findings and not blocked and not has_platform_docs:
        review_types = state.get("review_types") or []
        if not review_types:
            state.setdefault("warnings", []).append({
                "node": "generate_report",
                "message": "review_types is empty at generate_report, fallback finding skipped",
            })
        else:
            fallback_finding = {
                "finding_id": "finding_fallback_0",
                "finding_type": "insufficient",
                "risk_level": "low",
                "trigger_conditions": {
                    "rule_id": "system_fallback",
                    "rule_type": "system",
                    "title": "系统兜底",
                    "dedupe_key": "system_fallback",
                    "target_medications": [],
                    "evidence_spans": [],
                },
                "reasoning_path": "当前任务未产出可核验的结构化 finding，已触发兜底逻辑。",
                "recommendation": "请检查上传医疗文档是否完整，或点击「重跑」重新执行。",
                "confidence_score": 0.3,
                "evidence": [],
                "review_type": review_types[0],
            }
            findings = [fallback_finding]
            state["findings"] = findings
            final_outcome = "insufficient_info"
    elif not blocked and has_platform_docs and not findings and final_outcome == "insufficient_info":
        final_outcome = "normal"

    llm_input = {
        "run_id": state.get("run_id"),
        "llm_config_version": state.get("llm_config_version"),
        "blocked": blocked,
        "final_outcome": final_outcome,
        "findings": [
            {
                "finding_id": item.get("finding_id"),
                "finding_type": item.get("finding_type"),
                "risk_level": item.get("risk_level"),
                "has_evidence": bool(item.get("evidence")),
            }
            for item in findings
        ],
    }
    if llm_failure_diagnostics and not blocked:
        llm_result = {
            "overall_summary": "模型调用失败，未完成内涵质控；本次未生成可发布的病历质控问题。",
            "overall_risk_level": "low",
        }
        state.setdefault("llm_events", []).append({
            "task": "generate_report",
            "skipped": True,
            "reason": "upstream_llm_failure",
        })
    elif _is_chart_qc_report_state(state):
        llm_result = {
            "overall_summary": _fallback_summary(findings),
            "overall_risk_level": _fallback_overall_risk(findings, blocked),
        }
        state.setdefault("llm_events", []).append({
            "task": "generate_report",
            "skipped": True,
            "reason": "chart_qc_local_summary",
        })
    else:
        llm_result, llm_meta = llm_generate_report(llm_input)
        state.setdefault("llm_events", []).append(llm_meta)

    summary = _sanitize_summary(llm_result.get("overall_summary"))
    if not summary:
        if has_platform_docs and not findings:
            summary = f"已生成 {len(platform_document_outputs)} 个平台文档输出。"
        else:
            summary = _fallback_summary(findings)
    elif findings and _summary_conflicts_with_findings(summary, findings):
        summary = _fallback_summary(findings)
    risk_level = str(llm_result.get("overall_risk_level") or "").lower()
    max_finding_risk = _fallback_overall_risk(findings, blocked)
    if risk_level not in {"high", "medium", "low"}:
        risk_level = max_finding_risk
    elif RISK_ORDER.get(max_finding_risk, 0) > RISK_ORDER.get(risk_level, 0):
        risk_level = max_finding_risk

    report = {
        "final_outcome": final_outcome,
        "overall_summary": summary,
        "overall_risk_level": risk_level,
        "findings": state.get("findings", []),  # full findings for audit
    }
    if platform_document_outputs:
        report["platform_document_outputs"] = platform_document_outputs

    # Attach framework info for frontend display
    if state.get("missing_facts"):
        report["missing_facts"] = state["missing_facts"]
    if state.get("checked_facts"):
        report["checked_facts"] = state["checked_facts"]

    if final_outcome == "insufficient_info" and not blocked:
        if llm_failure_diagnostics:
            report["overall_summary"] = "模型调用失败，未完成内涵质控；本次未生成可发布的病历质控问题。"
            report["llm_runtime_failure"] = True
        else:
            report["overall_summary"] = "当前输入信息不足，仅输出「信息不足」结论；未产生可发布的用药判断。"
        report["overall_risk_level"] = "low"

    if blocked:
        report["overall_risk_level"] = "high"

    derived_views_status = str(state.get("derived_views_status") or "").strip().lower()
    if derived_views_status in {"ready", "partial", "failed"}:
        if derived_views_status == "ready":
            notice = "本次输出包含 AI 归纳结果（run-local 草案视图），仅用于辅助解释，不可视为病例真值。"
        elif derived_views_status == "partial":
            notice = "本次输出部分参考了 AI 归纳结果（run-local 草案视图）；草案生成存在降级，请结合稳定 facts 复核。"
        else:
            notice = "AI 归纳结果未能完整生成，本次分析已回退到稳定底座继续执行。"
        report["derived_views_notice"] = notice
        report["derived_views_status"] = derived_views_status
        report["degraded"] = derived_views_status in {"partial", "failed"}
        if derived_views_status == "failed":
            report["manual_review_recommended"] = True
        if notice not in report["overall_summary"]:
            report["overall_summary"] = f"{notice} {report['overall_summary']}".strip()

    state["report"] = report
    return state
