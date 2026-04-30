"""LLM-powered draft generation for chart-type skills.

V2: Uses LLM to generate checklist items from clinical intent.
Falls back to V1 rule-based generation on LLM failure.
"""
from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field
from app.llm.model_router import resolve_task_model

logger = logging.getLogger(__name__)


def _parse_markdown_units(text: str) -> list[dict[str, Any]]:
    """Parse LLM markdown output into normalized reasoning_units.

    Expected format:
        ## 单元名称 [review]
        任务：任务说明
        文书：admission_record, orders
        数据：patient_facts.medications, ...
        证据：检索意图1, 检索意图2
        - [严重不合理] 检查点内容
        - [不合理] 检查点内容
    """
    import re
    import time as _time

    if not text or not text.strip():
        return []

    units: list[dict[str, Any]] = []
    # Split by ## headers
    sections = re.split(r"(?=^## )", text.strip(), flags=re.MULTILINE)

    for idx, section in enumerate(sections):
        section = section.strip()
        if not section.startswith("## "):
            continue

        # Parse header: ## 名称 [类型]
        header_match = re.match(r"^##\s+(.+?)\s*\[(\w+)\]\s*$", section.split("\n")[0])
        if not header_match:
            header_match = re.match(r"^##\s+(.+?)$", section.split("\n")[0])
            if not header_match:
                continue
            unit_name = header_match.group(1).strip()
            unit_type = "review"
        else:
            unit_name = header_match.group(1).strip()
            unit_type = header_match.group(2).strip().lower()

        if unit_type not in ("review", "summary", "education"):
            unit_type = "review"

        # Parse fields
        task_template = ""
        section_roles: list[str] = []
        fact_paths: list[str] = []
        evidence_intents: list[str] = []
        checkpoints: list[dict[str, Any]] = []

        lines = section.split("\n")[1:]  # skip header
        for line in lines:
            line = line.strip()
            if not line:
                continue

            # Field lines
            if line.startswith("任务：") or line.startswith("任务:"):
                task_template = line.split("：", 1)[1].strip() if "：" in line else line.split(":", 1)[1].strip()
            elif line.startswith("文书：") or line.startswith("文书:"):
                raw = line.split("：", 1)[1].strip() if "：" in line else line.split(":", 1)[1].strip()
                section_roles = [r.strip() for r in raw.split(",") if r.strip()]
            elif line.startswith("数据：") or line.startswith("数据:"):
                raw = line.split("：", 1)[1].strip() if "：" in line else line.split(":", 1)[1].strip()
                fact_paths = [f.strip() for f in raw.split(",") if f.strip()]
            elif line.startswith("证据：") or line.startswith("证据:"):
                raw = line.split("：", 1)[1].strip() if "：" in line else line.split(":", 1)[1].strip()
                evidence_intents = [e.strip() for e in raw.split(",") if e.strip()]
            elif line.startswith("- ["):
                # Checkpoint: - [严重不合理] 内容
                cp_match = re.match(r"^-\s*\[([^\]]+)\]\s*(.+)$", line)
                if cp_match:
                    severity = cp_match.group(1).strip()
                    check_text = cp_match.group(2).strip()
                    checkpoints.append({
                        "id": f"{idx}.{len(checkpoints)+1}",
                        "check": check_text,
                        "severity": severity,
                        "source": "inline",
                        "rule_ref": "",
                    })

        # Build section_selectors
        section_selectors = []
        if section_roles:
            section_selectors.append({
                "by": "semantic_role",
                "values": section_roles,
                "required": True,
            })

        # Build fact_selectors
        fact_selectors = []
        for fp in fact_paths:
            alias = fp.rsplit(".", 1)[-1] if "." in fp else fp
            fact_selectors.append({"path": fp, "required": True, "alias": alias})

        unit_id = f"unit_{idx}_{int(_time.time())}"
        units.append({
            "unit_id": unit_id,
            "unit_name": unit_name,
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
            "task_template": task_template,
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
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        })

    return units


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
    if not settings.llm_enabled or settings.llm_mock_mode:
        return _fallback_result(clinical_intent)
    if not settings.llm_api_key and getattr(settings, "model_registry_enabled", "false") != "true":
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
        f"- 已有文书类型：{', '.join(existing_sections) if existing_sections else '无'}\n"
    )

    try:
        from app.llm.registry_runtime import post_chat_completion

        task_model = resolve_task_model("generate_chart_skill_draft", settings=settings)
        response_json = post_chat_completion(
            task_name="generate_chart_skill_draft",
            model_override=task_model,
            source_context={"source_kind": "admin_test", "source_id": "chart_skill_draft"},
            messages=[
                {"role": "system", "content": "你是临床药学专家。按要求的 markdown 格式输出审查单元，不要用 JSON。"},
                {"role": "user", "content": user_message},
            ],
            temperature=0.3,
            max_tokens=16000,
            timeout=120.0,
        )
        content = response_json["choices"][0]["message"]["content"]
        logger.info("Draft LLM returned %d chars", len(content or ""))

        units = _parse_markdown_units(content)
        if not units:
            logger.warning("No units parsed from LLM markdown output")
            return _fallback_result(clinical_intent)

        total_items = sum(len(u.get("checkpoints", [])) for u in units)
        return {
            "reasoning_units": units,
            "severity_levels": ["严重不合理", "不合理", "需关注"],
            "source": "llm",
            "total_items": total_items,
            "total_units": len(units),
        }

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
