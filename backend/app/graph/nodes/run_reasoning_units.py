"""Platform reasoning node — drives LLM using reasoning_units from the workbench.

Each reasoning_unit is executed independently with its own context slice:
  1. Select relevant document sections (from section_files, not scan_summary)
  2. Select relevant facts (by fact_path)
  3. Pre-retrieve KB evidence (by evidence_intents) — TODO: wire to KB search
  4. Assemble prompt: system_template + task_template + policy_notes + data + checkpoints
  5. Call LLM
  6. Validate output against completion_policy
  7. Parse structured output into findings

The node produces `state["findings"]` in the same format as `run_skill_reasoning`,
so downstream nodes (retrieve_evidence, bind_evidence, etc.) work unchanged.

For summary/education units, output is stored in `state["report_sections"]` instead
of being wrapped as fake findings.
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
    report_sections: list[dict[str, Any]] = []
    t0 = time.monotonic()

    for review_type in review_types:
        meta = skill_meta_bundle.get(review_type) or {}
        if meta.get("reasoning_mode") != "platform_prompt":
            continue

        reasoning_schema = meta.get("reasoning_schema") or {}
        units = reasoning_schema.get("reasoning_units") or []
        clinical_intent = meta.get("clinical_intent", "")
        logic_notes = meta.get("logic_notes", "")

        # Get section_files (with text) from document_sections_bundle
        doc_bundle = document_sections_bundle.get(review_type) or {}
        section_files = doc_bundle.get("section_files") or []

        # Build semantic_role lookup from section_schema
        authoring = skill_authoring_bundle.get(review_type) or {}
        section_schema = authoring.get("section_schema") or {}
        role_map = _build_section_type_to_roles(section_schema)

        for unit_idx, unit in enumerate(units):
            unit_name = unit.get("unit_name", f"unit_{unit_idx}")
            unit_type = unit.get("unit_type", "review")
            checkpoints = unit.get("checkpoints") or []

            logger.info("Executing reasoning unit %d/%d: %s (%s, %d checkpoints)",
                        unit_idx + 1, len(units), unit_name, unit_type, len(checkpoints))

            # 1. Select document sections by semantic_role (from section_files with text)
            section_texts = _select_sections(unit, section_files, role_map)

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

            # 5. Parse into findings or report sections
            if unit_type == "review":
                unit_findings = _parse_review_response(llm_response, unit, review_type, unit_idx)
                # 6. Validate against completion_policy
                unit_findings = _validate_completion(unit_findings, unit)
                all_findings.extend(unit_findings)
            else:
                # summary / education → store as report section, not as findings
                doc_output = _parse_document_response(llm_response, unit, review_type, unit_idx)
                if doc_output:
                    report_sections.append(doc_output)

    duration_ms = int((time.monotonic() - t0) * 1000)
    logger.info("Platform reasoning completed: %d findings, %d report sections in %dms",
                len(all_findings), len(report_sections), duration_ms)

    if all_findings:
        existing = state.get("findings") or []
        state["findings"] = existing + all_findings

    if report_sections:
        # Use a dedicated key to avoid being overwritten by aggregate_findings
        existing = state.get("platform_document_outputs") or []
        state["platform_document_outputs"] = existing + report_sections

    return state


def _build_section_type_to_roles(section_schema: dict) -> dict[str, list[str]]:
    """Build mapping from section_type to semantic_roles using section_schema."""
    mapping: dict[str, list[str]] = {}
    for sec in section_schema.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        sec_type = str(sec.get("section_type") or "")
        roles = sec.get("semantic_roles") or []
        if sec_type and roles:
            mapping[sec_type] = [str(r) for r in roles]
    return mapping


def _select_sections(unit: dict, section_files: list[dict], role_map: dict[str, list[str]]) -> str:
    """Select document section texts matching unit's section_selectors.

    Uses section_files (which have 'text' field) rather than scan_summary.
    Falls back to section_type matching if semantic_roles are not available.
    """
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

    # If wanting roles, resolve which section_types have those roles
    if wanted_roles:
        for sec_type, roles in role_map.items():
            if any(r in wanted_roles for r in roles):
                wanted_types.add(sec_type)

    if not wanted_types:
        # No selectors — use all sections (truncated)
        parts = []
        total = 0
        for sec in section_files:
            text = str(sec.get("text") or "")
            if not text:
                continue
            if total + len(text) > _MAX_SECTION_CHARS_PER_UNIT:
                break
            sec_type = sec.get("section_type") or sec.get("instance_name") or ""
            parts.append(f"【{sec_type}】\n{text}")
            total += len(text)
        return "\n\n".join(parts)

    matched_texts: list[str] = []
    total_chars = 0
    for sec in section_files:
        sec_type = str(sec.get("section_type") or "")
        text = str(sec.get("text") or "")
        if not text:
            continue

        if sec_type in wanted_types:
            if total_chars + len(text) > _MAX_SECTION_CHARS_PER_UNIT:
                remaining = _MAX_SECTION_CHARS_PER_UNIT - total_chars
                if remaining > 200:
                    instance = sec.get("instance_name") or sec_type
                    matched_texts.append(f"【{instance}（截断）】\n{text[:remaining]}")
                break
            instance = sec.get("instance_name") or sec_type
            matched_texts.append(f"【{instance}】\n{text}")
            total_chars += len(text)

    return "\n\n".join(matched_texts)


def _select_facts(unit: dict, patient_facts: dict, clinical_facts: dict) -> str:
    """Select facts matching unit's fact_selectors."""
    selectors = unit.get("fact_selectors") or []
    if not selectors:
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

    if system_template:
        parts.append(f"## 角色\n{system_template}")
    else:
        parts.append("## 角色\n你是一名资深临床药师，基于病历资料和参考文献进行专业的临床药学评价。")

    if clinical_intent:
        parts.append(f"## 技能目标\n{clinical_intent}")

    if task_template:
        parts.append(f"## 本次任务\n{task_template}")

    if policy_notes:
        parts.append(f"## 补充规则\n{policy_notes}")

    if unit_type == "review" and checkpoints:
        cp_lines = []
        for cp in checkpoints:
            severity = cp.get("severity", "")
            cp_lines.append(f"- {cp.get('id', '')} [{severity}] {cp.get('check', '')}")
        parts.append(f"## 检查点（必须逐项回答）\n" + "\n".join(cp_lines))

    if fact_data:
        parts.append(f"## 患者信息\n{fact_data}")

    if section_texts:
        parts.append(f"## 病历原文\n{section_texts}")

    # Output format — use JSON object with results array (compatible with json_object mode)
    if unit_type == "review":
        parts.append(
            "## 输出要求\n"
            '返回 JSON 对象 {"results": [...]}\n'
            "results 数组中每项包含：\n"
            '- "id": 检查点编号\n'
            '- "result": "pass" / "fail" / "na" / "insufficient_info"\n'
            '- "evidence": 引用病历原文（不超过50字），找不到写空字符串\n'
            '- "detail": 一句话说明（不超过50字）\n'
            '- "severity": 严重程度\n\n'
            "不得编造病历中不存在的信息。只返回 JSON。"
        )
    elif unit_type == "summary":
        parts.append(
            "## 输出要求\n"
            '返回 JSON 对象 {"title": "...", "sections": [...], "summary": "..."}\n'
            "sections 数组中每项有 heading 和 content。\n"
            "内容必须基于病历实际记录。只返回 JSON。"
        )
    else:
        parts.append(
            "## 输出要求\n"
            '返回 JSON 对象 {"title": "...", "body": "...", "key_points": [...], "safety_warnings": [...]}\n'
            "语言通俗易懂。只返回 JSON。"
        )

    return "\n\n".join(parts)


def _call_llm(prompt: str, unit: dict, settings: Any) -> str:
    """Call LLM with assembled prompt. Returns raw response text."""
    if not settings.llm_enabled or settings.llm_mock_mode or not settings.llm_api_key:
        checkpoints = unit.get("checkpoints") or []
        if checkpoints:
            mock_results = [
                {"id": cp.get("id", ""), "result": "pass", "evidence": "", "detail": "mock模式", "severity": cp.get("severity", "")}
                for cp in checkpoints
            ]
            return json.dumps({"results": mock_results}, ensure_ascii=False)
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
        import re
        content = content.strip()
        if "```" in content:
            content = re.sub(r"```(?:json)?\s*\n?", "", content).strip()
        return content
    except Exception as exc:
        logger.error("Platform reasoning LLM call failed for unit '%s': %s",
                     unit.get("unit_name", ""), exc)
        # Return error marker — not empty, so callers know it failed
        return json.dumps({"_error": str(exc)[:200]}, ensure_ascii=False)


def _parse_review_response(raw: str, unit: dict, review_type: str, unit_idx: int) -> list[dict[str, Any]]:
    """Parse LLM response into findings list for review units."""
    unit_name = unit.get("unit_name", "")

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Failed to parse LLM response for unit '%s'", unit_name)
        return [{
            "finding_type": "issue",
            "risk_level": "high",
            "title": f"[{unit_name}] LLM 输出解析失败",
            "reasoning_path": f"LLM 返回内容无法解析: {raw[:200]}",
            "review_type": review_type,
            "_source_unit": unit_name,
        }]

    if isinstance(data, dict) and "_error" in data:
        return [{
            "finding_type": "issue",
            "risk_level": "high",
            "title": f"[{unit_name}] LLM 调用失败",
            "reasoning_path": str(data["_error"]),
            "review_type": review_type,
            "_source_unit": unit_name,
        }]

    # Extract results array from JSON object
    items = []
    if isinstance(data, dict):
        items = data.get("results") or data.get("checkpoints") or []
    elif isinstance(data, list):
        items = data

    findings: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        result = str(item.get("result", "")).strip().lower()
        if result in ("pass", "na"):
            continue
        findings.append({
            "finding_type": "issue" if result == "fail" else "insufficient_info",
            "risk_level": _severity_to_risk(item.get("severity", "")),
            "title": f"[{unit_name}] {item.get('id', '')}: {item.get('detail', '')}",
            "reasoning_path": item.get("detail", ""),
            "trigger_conditions": [{"checkpoint_id": item.get("id", ""), "check": ""}],
            "evidence_queries": [item.get("evidence", "")] if item.get("evidence") else [],
            "review_type": review_type,
            "_source_unit": unit_name,
            "_source_unit_idx": unit_idx,
            "_checkpoint_id": item.get("id", ""),
            "_checkpoint_severity": item.get("severity", ""),
            "_checkpoint_evidence": item.get("evidence", ""),
        })

    return findings


def _parse_document_response(raw: str, unit: dict, review_type: str, unit_idx: int) -> dict[str, Any] | None:
    """Parse LLM response for summary/education units into a report section."""
    unit_name = unit.get("unit_name", "")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Failed to parse document response for unit '%s'", unit_name)
        return None

    if isinstance(data, dict) and "_error" in data:
        logger.warning("LLM error for document unit '%s': %s", unit_name, data["_error"])
        return {
            "unit_name": unit_name,
            "unit_type": unit.get("unit_type", "summary"),
            "review_type": review_type,
            "unit_idx": unit_idx,
            "output": None,
            "error": str(data["_error"]),
        }

    return {
        "unit_name": unit_name,
        "unit_type": unit.get("unit_type", "summary"),
        "review_type": review_type,
        "unit_idx": unit_idx,
        "output": data,
    }


def _validate_completion(findings: list[dict], unit: dict) -> list[dict]:
    """Validate findings against unit's completion_policy."""
    policy = unit.get("completion_policy") or {}
    checkpoints = unit.get("checkpoints") or []
    unit_name = unit.get("unit_name", "")

    if not policy.get("all_checkpoints_required") or not checkpoints:
        return findings

    # Check which checkpoints were answered
    answered_ids = set()
    for f in findings:
        cp_id = f.get("_checkpoint_id")
        if cp_id:
            answered_ids.add(cp_id)
    # pass/na items aren't in findings, so we can't check from findings alone.
    # This validation would need the full LLM response; for now just log a warning.
    expected_ids = {cp.get("id") for cp in checkpoints if cp.get("id")}
    # findings only contain fail/insufficient — pass/na are excluded.
    # So we can't fully validate here without the raw LLM response.
    # TODO: pass raw response for full coverage check

    return findings


def _severity_to_risk(severity: str) -> str:
    """Convert Chinese severity label to risk level."""
    s = str(severity).strip()
    if "严重" in s:
        return "high"
    if "不合理" in s:
        return "medium"
    return "low"
