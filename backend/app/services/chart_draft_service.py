"""LLM-powered draft generation for chart-type skills.

V2: Uses LLM to generate checklist items from clinical intent.
Falls back to V1 rule-based generation on LLM failure.
"""
from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


# ── Pydantic output model for LLM structured output ──

class DraftChecklistItem(BaseModel):
    id: str = ""
    group: str = ""
    field: str = ""
    check: str = ""
    severity: str = "需关注"


class DraftChecklistCategory(BaseModel):
    category_name: str = ""
    description: str = ""
    items: list[DraftChecklistItem] = Field(default_factory=list)


class DraftReportSection(BaseModel):
    key: str = ""
    title: str = ""
    kind: str = "grouped_issue_tables"


class ChartSkillDraftOutput(BaseModel):
    checklist_categories: list[DraftChecklistCategory] = Field(default_factory=list)
    severity_levels: list[str] = Field(default_factory=lambda: ["严重不合理", "不合理", "需关注"])
    report_sections: list[DraftReportSection] = Field(default_factory=list)


# ── Main generation function ──

def generate_draft_with_llm(
    *,
    clinical_intent: str,
    focus_areas: list[str],
    target_department: str | None = None,
    existing_sections: list[str] | None = None,
) -> dict[str, Any]:
    """Generate checklist draft using LLM.

    Returns a dict with:
      - checklist_categories: list of categories with items
      - severity_levels: recommended severity grades
      - report_sections: suggested report structure
      - source: "llm" or "llm_fallback_rule"
    """
    from app.llm import get_llm_client

    context = {
        "clinical_intent": clinical_intent,
        "focus_areas": focus_areas,
        "target_department": target_department or "",
        "existing_sections": existing_sections or [],
    }

    try:
        result, meta = get_llm_client().call_structured(
            task_name="generate_chart_skill_draft",
            context=context,
            output_model=ChartSkillDraftOutput,
        )

        categories = result.get("checklist_categories") or []
        severity_levels = result.get("severity_levels") or ["严重不合理", "不合理", "需关注"]
        report_sections = result.get("report_sections") or []

        # Validate: must have at least 1 category with items
        total_items = sum(len(cat.get("items", [])) for cat in categories if isinstance(cat, dict))
        if total_items == 0:
            logger.warning("LLM draft returned 0 checklist items, falling back to rule-based")
            return _fallback_result(clinical_intent)

        return {
            "checklist_categories": categories,
            "severity_levels": severity_levels,
            "report_sections": report_sections,
            "source": "llm",
            "llm_mode": meta.get("llm_mode", "unknown"),
            "total_items": total_items,
        }

    except Exception as exc:
        logger.warning("LLM draft generation failed: %s, falling back to rule-based", exc)
        return _fallback_result(clinical_intent)


def _fallback_result(clinical_intent: str) -> dict[str, Any]:
    """Minimal rule-based fallback when LLM is unavailable."""
    return {
        "checklist_categories": [
            {
                "category_name": "基本检查",
                "description": f"基于「{clinical_intent[:30]}」的基础检查项（系统默认，请根据实际需要修改）",
                "items": [
                    {"id": "CK-01", "group": "基本要素", "field": "诊断明确性", "check": "是否有明确的临床诊断", "severity": "严重不合理"},
                    {"id": "CK-02", "group": "基本要素", "field": "用药指征", "check": "用药是否有明确指征", "severity": "不合理"},
                    {"id": "CK-03", "group": "基本要素", "field": "剂量合理性", "check": "给药剂量是否在推荐范围内", "severity": "不合理"},
                    {"id": "CK-04", "group": "基本要素", "field": "疗程评估", "check": "治疗疗程是否合理", "severity": "需关注"},
                    {"id": "CK-05", "group": "安全性", "field": "过敏史核查", "check": "是否核实患者药物过敏史", "severity": "严重不合理"},
                ],
            },
        ],
        "severity_levels": ["严重不合理", "不合理", "需关注"],
        "report_sections": [
            {"key": "overview", "title": "一、点评概览", "kind": "metrics_table"},
            {"key": "details", "title": "二、问题明细", "kind": "grouped_issue_tables"},
            {"key": "warnings", "title": "三、完整性警告", "kind": "warnings_list"},
        ],
        "source": "llm_fallback_rule",
        "total_items": 5,
    }


def draft_to_facts_contract(draft: dict[str, Any]) -> dict[str, Any]:
    """Convert LLM draft output to facts_contract format (with checklist outputs)."""
    categories = draft.get("checklist_categories") or []
    outputs = []
    for cat in categories:
        if not isinstance(cat, dict):
            continue
        name = cat.get("category_name", "")
        items = []
        for item in cat.get("items", []):
            if not isinstance(item, dict):
                continue
            items.append({
                "id": item.get("id", ""),
                "group": item.get("group", ""),
                "field": item.get("field", ""),
                "check": item.get("check", ""),
                "severity": item.get("severity", ""),
                "rule_ref": "",
            })
        outputs.append({
            "checklist_category": name,
            "section_type": name,
            "result_file_key": f"result_draft_{len(outputs)}",
            "checklist": {
                "section_type": name,
                "description": cat.get("description", ""),
                "items": items,
            },
        })
    return {
        "outputs": outputs,
    }


def draft_to_report_template(draft: dict[str, Any]) -> dict[str, Any]:
    """Convert LLM draft output to report_template format."""
    sections = []
    for sec in draft.get("report_sections", []):
        if not isinstance(sec, dict):
            continue
        sections.append({
            "key": sec.get("key", ""),
            "title": sec.get("title", ""),
            "kind": sec.get("kind", "grouped_issue_tables"),
        })
    severity = draft.get("severity_levels", ["严重不合理", "不合理", "需关注"])
    return {
        "template_id": "llm_draft_generated",
        "template_name": "AI 生成报告模板",
        "format": "markdown",
        "sections": sections,
        "severity_order": severity,
        "footer_note": "本报告由 AI 系统自动生成，建议结合临床实际复核。",
    }
