"""Platform reasoning node — drives LLM using reasoning_units from the workbench.

Each reasoning_unit is executed independently with its own context slice:
  1. Select relevant document sections (by semantic_role)
  2. Select relevant facts (by fact_path)
  3. Pre-retrieve KB evidence (by evidence_intents)
  4. Assemble prompt: system_template + task_template + policy_notes + data + checkpoints
  5. Call LLM
  6. Parse structured output into findings

The node produces `state["findings"]` in the same format as `run_skill_reasoning`,
so downstream nodes (retrieve_evidence, bind_evidence, etc.) work unchanged.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from app.graph.state import GraphState

logger = logging.getLogger(__name__)

_MAX_SECTION_CHARS_PER_UNIT = 6000
_MAX_FACTS_CHARS = 2000


def run_reasoning_units(state: GraphState) -> GraphState:
    """Execute reasoning_units from the platform workbench."""
    from app.core.config import get_settings

    settings = get_settings()
    skill_meta_bundle = state.get("skill_meta_bundle") or {}
    skill_authoring_bundle = state.get("skill_authoring_bundle") or {}
    document_sections_bundle = state.get("document_sections_bundle") or {}
    patient_facts = state.get("patient_facts") or {}
    clinical_facts = state.get("clinical_decision_facts") or {}
    review_types = state.get("review_types") or []

    all_findings: list[dict[str, Any]] = []
    t0 = time.monotonic()

    for review_type in review_types:
        meta = skill_meta_bundle.get(review_type) or {}
        if meta.get("reasoning_mode") != "platform_prompt":
            continue

        reasoning_schema = meta.get("reasoning_schema") or {}
        units = reasoning_schema.get("reasoning_units") or []
        clinical_intent = meta.get("clinical_intent", "")
        logic_notes = meta.get("logic_notes", "")

        # Get document sections for this review_type
        doc_bundle = document_sections_bundle.get(review_type) or {}
        scan_summary = doc_bundle.get("scan_summary") or {}
        all_sections = scan_summary.get("sections") or []

        for unit_idx, unit in enumerate(units):
            unit_name = unit.get("unit_name", f"unit_{unit_idx}")
            unit_type = unit.get("unit_type", "review")
            checkpoints = unit.get("checkpoints") or []

            logger.info("Executing reasoning unit %d/%d: %s (%s, %d checkpoints)",
                        unit_idx + 1, len(units), unit_name, unit_type, len(checkpoints))

            # 1. Select document sections by semantic_role
            section_texts = _select_sections(unit, all_sections)

            # 2. Select facts
            fact_data = _select_facts(unit, patient_facts, clinical_facts)

            # 3. Assemble prompt
            prompt = _assemble_prompt(
                unit=unit,
                clinical_intent=clinical_intent,
                logic_notes=logic_notes,
                section_texts=section_texts,
                fact_data=fact_data,
            )

            # 4. Call LLM
            llm_response = _call_llm(prompt, unit, settings)

            # 5. Parse into findings
            unit_findings = _parse_response(llm_response, unit, review_type, unit_idx)
            all_findings.extend(unit_findings)

    duration_ms = int((time.monotonic() - t0) * 1000)
    logger.info("Platform reasoning completed: %d findings in %dms", len(all_findings), duration_ms)

    if all_findings:
        existing = state.get("findings") or []
        state["findings"] = existing + all_findings

    return state


def _select_sections(unit: dict, all_sections: list[dict]) -> str:
    """Select document section texts matching unit's section_selectors."""
    selectors = unit.get("section_selectors") or []
    wanted_roles: set[str] = set()
    wanted_types: set[str] = set()

    for sel in selectors:
        if not isinstance(sel, dict):
            continue
        by = sel.get("by", "")
        values = sel.get("values") or []
        if by == "semantic_role":
            wanted_roles.update(str(v) for v in values)
        elif by == "section_type":
            wanted_types.update(str(v) for v in values)

    if not wanted_roles and not wanted_types:
        # No selectors — use all sections (truncated)
        parts = []
        total = 0
        for sec in all_sections:
            text = str(sec.get("text") or "")
            if total + len(text) > _MAX_SECTION_CHARS_PER_UNIT:
                break
            parts.append(f"【{sec.get('section_type', '')}】\n{text}")
            total += len(text)
        return "\n\n".join(parts)

    matched_texts: list[str] = []
    total_chars = 0
    for sec in all_sections:
        sec_type = str(sec.get("section_type") or "")
        sec_roles = sec.get("semantic_roles") or []
        if isinstance(sec_roles, str):
            sec_roles = [sec_roles]

        role_match = any(r in wanted_roles for r in sec_roles)
        type_match = sec_type in wanted_types

        if role_match or type_match:
            text = str(sec.get("text") or "")
            if total_chars + len(text) > _MAX_SECTION_CHARS_PER_UNIT:
                remaining = _MAX_SECTION_CHARS_PER_UNIT - total_chars
                if remaining > 200:
                    matched_texts.append(f"【{sec_type}（截断）】\n{text[:remaining]}")
                break
            matched_texts.append(f"【{sec_type}】\n{text}")
            total_chars += len(text)

    return "\n\n".join(matched_texts)


def _select_facts(unit: dict, patient_facts: dict, clinical_facts: dict) -> str:
    """Select facts matching unit's fact_selectors."""
    selectors = unit.get("fact_selectors") or []
    if not selectors:
        # Default: include basic patient info
        parts = []
        for key in ("diagnoses", "medications", "allergies"):
            val = patient_facts.get(key)
            if val:
                parts.append(f"{key}: {json.dumps(val, ensure_ascii=False)[:500]}")
        return "\n".join(parts)

    parts = []
    for sel in selectors:
        if not isinstance(sel, dict):
            continue
        path = str(sel.get("path", ""))
        alias = str(sel.get("alias", path))
        # Resolve path like "patient_facts.medications"
        segments = path.split(".")
        source = patient_facts if segments[0] == "patient_facts" else clinical_facts
        value = source
        for seg in segments[1:]:
            if isinstance(value, dict):
                value = value.get(seg)
            else:
                value = None
                break
        if value is not None:
            text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
            parts.append(f"{alias}: {text[:500]}")

    return "\n".join(parts)


def _assemble_prompt(
    *,
    unit: dict,
    clinical_intent: str,
    logic_notes: str,
    section_texts: str,
    fact_data: str,
) -> str:
    """Assemble the complete LLM prompt for one reasoning unit."""
    unit_type = unit.get("unit_type", "review")
    system_template = unit.get("system_template") or ""
    task_template = unit.get("task_template") or ""
    policy_notes = unit.get("policy_notes") or ""
    checkpoints = unit.get("checkpoints") or []

    parts: list[str] = []

    # System role
    if system_template:
        parts.append(f"## 角色\n{system_template}")
    else:
        parts.append("## 角色\n你是一名资深临床药师，基于病历资料和参考文献进行专业的临床药学评价。")

    # Skill-level intent
    if clinical_intent:
        parts.append(f"## 技能目标\n{clinical_intent}")

    # Unit task
    if task_template:
        parts.append(f"## 本次任务\n{task_template}")

    # Policy notes
    if policy_notes:
        parts.append(f"## 补充规则\n{policy_notes}")

    # Checkpoints (for review type)
    if unit_type == "review" and checkpoints:
        cp_lines = []
        for cp in checkpoints:
            severity = cp.get("severity", "")
            cp_lines.append(f"- {cp.get('id', '')} [{severity}] {cp.get('check', '')}")
        parts.append(f"## 检查点（必须逐项回答）\n" + "\n".join(cp_lines))

    # Patient facts
    if fact_data:
        parts.append(f"## 患者信息\n{fact_data}")

    # Document sections
    if section_texts:
        parts.append(f"## 病历原文\n{section_texts}")

    # Output format
    if unit_type == "review":
        parts.append(
            "## 输出要求\n"
            "对每个检查点逐项回答，返回 JSON 数组，每项包含：\n"
            '- "id": 检查点编号\n'
            '- "result": "pass" / "fail" / "na" / "insufficient_info"\n'
            '- "evidence": 引用病历原文（不超过50字），找不到写空字符串\n'
            '- "detail": 一句话说明（不超过50字）\n'
            '- "severity": 严重程度\n\n'
            "不得编造病历中不存在的信息。只返回 JSON 数组，不要包含解释文字。"
        )
    elif unit_type == "summary":
        parts.append(
            "## 输出要求\n"
            "生成结构化文档，返回 JSON 对象，包含：\n"
            '- "title": 标题\n'
            '- "sections": 章节数组，每项有 "heading" 和 "content"\n'
            '- "summary": 总结\n\n'
            "内容必须基于病历实际记录。只返回 JSON，不要包含解释文字。"
        )
    else:
        parts.append(
            "## 输出要求\n"
            "生成面向患者的指导内容，返回 JSON 对象，包含：\n"
            '- "title": 标题\n'
            '- "body": 正文（markdown）\n'
            '- "key_points": 要点列表\n'
            '- "safety_warnings": 安全警示列表\n\n'
            "语言通俗易懂。只返回 JSON，不要包含解释文字。"
        )

    return "\n\n".join(parts)


def _call_llm(prompt: str, unit: dict, settings: Any) -> str:
    """Call LLM with assembled prompt. Returns raw response text."""
    if not settings.llm_enabled or settings.llm_mock_mode or not settings.llm_api_key:
        # Mock response
        checkpoints = unit.get("checkpoints") or []
        if checkpoints:
            mock_results = [
                {"id": cp.get("id", ""), "result": "pass", "evidence": "", "detail": "mock模式", "severity": cp.get("severity", "")}
                for cp in checkpoints
            ]
            return json.dumps(mock_results, ensure_ascii=False)
        return json.dumps({"title": "Mock", "sections": [], "summary": "mock模式"}, ensure_ascii=False)

    import httpx
    try:
        response = httpx.post(
            f"{settings.llm_api_base}/chat/completions",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            json={
                "model": settings.llm_model_name,
                "messages": [
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.2,
                "max_tokens": 4000,
                "response_format": {"type": "json_object"},
            },
            timeout=120.0,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        # Strip markdown
        import re
        content = content.strip()
        if "```" in content:
            content = re.sub(r"```(?:json)?\s*\n?", "", content).strip()
        return content
    except Exception as exc:
        logger.warning("Platform reasoning LLM call failed: %s", exc)
        return "[]"


def _parse_response(raw: str, unit: dict, review_type: str, unit_idx: int) -> list[dict[str, Any]]:
    """Parse LLM response into findings list."""
    unit_name = unit.get("unit_name", "")
    unit_type = unit.get("unit_type", "review")

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Failed to parse LLM response for unit %s", unit_name)
        return []

    findings: list[dict[str, Any]] = []

    if unit_type == "review":
        # Expect array of checkpoint results
        items = data if isinstance(data, list) else data.get("results") or data.get("checkpoints") or []
        for item in items:
            if not isinstance(item, dict):
                continue
            result = str(item.get("result", "")).strip().lower()
            if result in ("pass", "na"):
                continue  # Only emit findings for issues
            findings.append({
                "finding_type": "issue" if result == "fail" else "insufficient_info",
                "risk_level": _severity_to_risk(item.get("severity", "")),
                "title": f"[{unit_name}] {item.get('id', '')}: {item.get('detail', '')}",
                "reasoning_path": item.get("detail", ""),
                "trigger_conditions": [{"checkpoint_id": item.get("id", ""), "check": item.get("check", "")}],
                "evidence_queries": [item.get("evidence", "")] if item.get("evidence") else [],
                "review_type": review_type,
                "_source_unit": unit_name,
                "_source_unit_idx": unit_idx,
                "_checkpoint_id": item.get("id", ""),
                "_checkpoint_severity": item.get("severity", ""),
                "_checkpoint_evidence": item.get("evidence", ""),
            })

    elif unit_type in ("summary", "education"):
        # Wrap document output as a single "ok" finding for downstream compatibility
        findings.append({
            "finding_type": "ok",
            "risk_level": "low",
            "title": f"[{unit_name}] 生成完成",
            "reasoning_path": json.dumps(data, ensure_ascii=False)[:2000],
            "review_type": review_type,
            "_source_unit": unit_name,
            "_source_unit_idx": unit_idx,
            "_output_document": data,
        })

    return findings


def _severity_to_risk(severity: str) -> str:
    """Convert Chinese severity label to risk level."""
    s = str(severity).strip()
    if "严重" in s:
        return "high"
    if "不合理" in s:
        return "medium"
    return "low"
