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
    skill_description: str = "",
    focus_areas: list[str],
    target_department: str | None = None,
    existing_sections: list[str] | None = None,
) -> dict[str, Any]:
    """Generate checklist draft using LLM.

    Uses direct chat completion with JSON response parsing
    instead of structured output (which has issues with complex nested schemas).

    Returns a dict with:
      - checklist_categories: list of categories with items
      - severity_levels: recommended severity grades
      - report_sections: suggested report structure
      - source: "llm" or "llm_fallback_rule"
    """
    import json as _json
    from app.core.config import get_settings
    from app.llm.prompt_loader import load_prompt

    settings = get_settings()
    if not settings.llm_enabled or settings.llm_mock_mode or not settings.llm_api_key:
        return _fallback_result(clinical_intent)

    task_prompt = load_prompt("tasks", "generate_chart_skill_draft")

    skill_desc_section = f"- 技能说明：{skill_description}\n" if skill_description else ""
    user_message = (
        f"{task_prompt}\n\n"
        f"## 用户输入\n\n"
        f"- 临床意图：{clinical_intent}\n"
        f"{skill_desc_section}"
        f"- 关注方向：{', '.join(focus_areas) if focus_areas else '无'}\n"
        f"- 目标科室：{target_department or '未指定'}\n"
        f"- 已有文书类型：{', '.join(existing_sections) if existing_sections else '无'}\n\n"
        f"请直接返回 JSON，不要包含 markdown 代码块标记。"
    )

    try:
        import httpx
        response = httpx.post(
            f"{settings.llm_api_base}/chat/completions",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            json={
                "model": "MiniMax-M2.5",
                "messages": [
                    {"role": "system", "content": "你是临床药学专家。只返回 JSON 格式的结构化输出，不要包含任何解释文字或 markdown 标记。"},
                    {"role": "user", "content": user_message},
                ],
                "temperature": 0.3,
                "max_tokens": 16000,
                "response_format": {"type": "json_object"},
            },
            timeout=120.0,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]

        # Strip markdown code block if present
        import re
        content = content.strip()
        # Handle ```json ... ``` wrapping (LLM sometimes ignores response_format)
        md_match = re.search(r"```(?:json)?\s*\n([\s\S]*?)```", content)
        if md_match:
            content = md_match.group(1).strip()
        elif "```" in content:
            content = re.sub(r"```(?:json)?\s*\n?", "", content).strip()
        # Also strip any leading non-JSON characters
        first_brace = content.find("{")
        if first_brace > 0:
            content = content[first_brace:]

        # Try parsing; if truncated JSON, attempt repair
        try:
            raw = _json.loads(content)
        except _json.JSONDecodeError as first_err:
            logger.warning("Draft JSON parse failed at pos %d: %s. Content[%d:%d]: %s",
                           first_err.pos, first_err.msg,
                           max(0, first_err.pos - 40), first_err.pos + 40,
                           content[max(0, first_err.pos - 40):first_err.pos + 40])
            # Repair attempt 1: fix common LLM JSON issues
            repaired = content
            # Fix unescaped newlines inside strings (common with checkpoint descriptions)
            repaired = re.sub(r'(?<=\w)\n(?=\s*")', ',\n', repaired)
            # Fix trailing commas before ] or }
            repaired = re.sub(r',\s*([}\]])', r'\1', repaired)
            # Strip trailing comma and close unclosed brackets
            repaired = repaired.rstrip().rstrip(",")
            open_braces = repaired.count("{") - repaired.count("}")
            open_brackets = repaired.count("[") - repaired.count("]")
            repaired += "]" * max(0, open_brackets) + "}" * max(0, open_braces)
            try:
                raw = _json.loads(repaired)
                logger.info("Repaired JSON from LLM (%d chars)", len(content))
            except _json.JSONDecodeError:
                # Repair attempt 2: truncate to last complete object
                last_brace = content.rfind("}")
                if last_brace > 0:
                    snippet = content[:last_brace + 1]
                    snippet = re.sub(r',\s*([}\]])', r'\1', snippet)
                    open_b = snippet.count("{") - snippet.count("}")
                    open_k = snippet.count("[") - snippet.count("]")
                    snippet += "]" * max(0, open_k) + "}" * max(0, open_b)
                    try:
                        raw = _json.loads(snippet)
                        logger.info("Recovered partial JSON (%d/%d chars)", last_brace, len(content))
                    except _json.JSONDecodeError:
                        raise
                else:
                    raise

        # Parse reasoning_units (new format) or checklist_categories (old format)
        reasoning_units = raw.get("reasoning_units") or []
        categories = raw.get("checklist_categories") or []
        severity_levels = raw.get("severity_levels") or ["严重不合理", "不合理", "需关注"]

        # If LLM returned reasoning_units format, convert to standardized schema
        if reasoning_units:
            units = _normalize_reasoning_units(reasoning_units)
            total_items = sum(len(u.get("checkpoints", [])) for u in units)
            if total_items == 0 and all(u.get("unit_type") == "review" for u in units):
                logger.warning("LLM draft returned review units with 0 checkpoints")
                return _fallback_result(clinical_intent)
            return {
                "reasoning_units": units,
                "severity_levels": severity_levels,
                "source": "llm",
                "total_items": total_items,
                "total_units": len(units),
            }

        # Fallback: old checklist_categories format → convert to reasoning_units
        if categories:
            units = _categories_to_reasoning_units(categories)
            total_items = sum(len(u.get("checkpoints", [])) for u in units)
            if total_items == 0:
                logger.warning("LLM draft returned 0 checklist items")
                return _fallback_result(clinical_intent)
            return {
                "reasoning_units": units,
                "severity_levels": severity_levels,
                "source": "llm",
                "total_items": total_items,
                "total_units": len(units),
            }

        logger.warning("LLM draft returned no reasoning_units or checklist_categories")
        return _fallback_result(clinical_intent)

    except Exception as exc:
        logger.warning("LLM draft generation failed: %s, falling back to rule-based", exc, exc_info=True)
        return _fallback_result(clinical_intent)


def _normalize_reasoning_units(raw_units: list) -> list[dict[str, Any]]:
    """Normalize LLM-generated reasoning_units into standard schema."""
    units = []
    for i, ru in enumerate(raw_units):
        if not isinstance(ru, dict):
            continue
        unit_id = f"unit_{i}_{int(__import__('time').time())}"
        unit_type = str(ru.get("unit_type", "review")).strip()
        if unit_type not in ("review", "summary", "education"):
            unit_type = "review"

        # Normalize checkpoints
        checkpoints = []
        for cp in ru.get("checkpoints") or []:
            if not isinstance(cp, dict):
                continue
            check_text = str(cp.get("check") or cp.get("checkpoint") or cp.get("content") or "")
            checkpoints.append({
                "id": str(cp.get("id", f"{i+1}.{len(checkpoints)+1}")),
                "check": check_text,
                "severity": str(cp.get("severity", "需关注")),
                "source": "inline",
                "rule_ref": "",
            })

        # Normalize section_selectors from section_roles
        section_roles = ru.get("section_roles") or []
        section_selectors = []
        if section_roles:
            section_selectors.append({
                "by": "semantic_role",
                "values": [str(r) for r in section_roles if r],
                "required": True,
            })

        # Normalize fact_selectors from fact_paths
        fact_selectors = []
        for fp in ru.get("fact_paths") or []:
            fp = str(fp).strip()
            if fp:
                alias = fp.rsplit(".", 1)[-1] if "." in fp else fp
                fact_selectors.append({"path": fp, "required": True, "alias": alias})

        # Evidence plan — LLM may return string instead of array
        raw_intents = ru.get("evidence_intents") or []
        if isinstance(raw_intents, str):
            raw_intents = [raw_intents]
        evidence_intents = [str(e) for e in raw_intents if e]

        units.append({
            "unit_id": unit_id,
            "unit_name": str(ru.get("unit_name", f"审查单元 {i+1}")),
            "unit_type": unit_type,
            "section_selectors": section_selectors,
            "fact_selectors": fact_selectors,
            "evidence_plan": {
                "intents": evidence_intents,
                "query_templates": [],
                "max_chunks": 8,
                "citation_policy": "require_for_fail",
            },
            "checkpoints": checkpoints,
            "system_template": "",
            "task_template": str(ru.get("task_template", "")),
            "policy_notes": "",
            "output_schema": {
                "schema_version": "v0",
                "type": "checklist_review" if unit_type == "review" else "summary_document",
                "per_item": ["result", "evidence", "detail", "severity"] if unit_type == "review" else None,
                "citation_policy": "require_for_fail",
            },
            "completion_policy": {
                "all_checkpoints_required": unit_type == "review",
                "allow_insufficient_info": True,
                "missing_evidence_action": "block",
            },
        })
    return units


def _categories_to_reasoning_units(categories: list) -> list[dict[str, Any]]:
    """Convert old checklist_categories format to reasoning_units."""
    units = []
    for cat in categories:
        if not isinstance(cat, dict):
            continue
        # Treat each category as a review unit
        raw_unit = {
            "unit_name": cat.get("category_name", ""),
            "unit_type": "review",
            "task_template": str(cat.get("description", "")),
            "section_roles": ["admission_record", "orders", "discharge_summary"],
            "fact_paths": ["patient_facts.medications", "patient_facts.diagnoses"],
            "evidence_intents": [cat.get("category_name", "")],
            "checkpoints": cat.get("items", []),
        }
        units.append(raw_unit)
    return _normalize_reasoning_units(units)


def _fallback_result(clinical_intent: str) -> dict[str, Any]:
    """Minimal rule-based fallback when LLM is unavailable."""
    fallback_units = _normalize_reasoning_units([{
        "unit_name": "基本审查",
        "unit_type": "review",
        "task_template": f"基于「{clinical_intent[:50]}」进行基础用药合理性审查（系统默认，请根据实际需要修改）",
        "section_roles": ["admission_record", "orders", "discharge_summary"],
        "fact_paths": ["patient_facts.medications", "patient_facts.diagnoses"],
        "evidence_intents": [clinical_intent[:30] if clinical_intent else "用药合理性"],
        "checkpoints": [
            {"id": "CK-01", "check": "是否有明确的临床诊断", "severity": "严重不合理"},
            {"id": "CK-02", "check": "用药是否有明确指征", "severity": "不合理"},
            {"id": "CK-03", "check": "给药剂量是否在推荐范围内", "severity": "不合理"},
            {"id": "CK-04", "check": "治疗疗程是否合理", "severity": "需关注"},
            {"id": "CK-05", "check": "是否核实患者药物过敏史", "severity": "严重不合理"},
        ],
    }])
    return {
        "reasoning_units": fallback_units,
        "severity_levels": ["严重不合理", "不合理", "需关注"],
        "source": "llm_fallback_rule",
        "total_items": 5,
        "total_units": 1,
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
