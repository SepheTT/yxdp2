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

For summary/education units, output is stored in `state["platform_document_outputs"]`
instead of being wrapped as fake findings.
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
    executed_platform_review = False

    for review_type in review_types:
        meta = skill_meta_bundle.get(review_type) or {}
        if meta.get("reasoning_mode") != "platform_prompt":
            continue
        executed_platform_review = True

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

            # 2b. Build unit_fact_pack — stable structured facts for this unit
            unit_fact_pack = _build_unit_fact_pack(unit, patient_facts, clinical_facts, state)

            # 3-5. For review units with many checkpoints, split into batches
            if unit_type == "review":
                _MAX_CPS_PER_BATCH = 3
                all_cp = list(checkpoints)
                batches = [all_cp[i:i + _MAX_CPS_PER_BATCH] for i in range(0, len(all_cp), _MAX_CPS_PER_BATCH)] if all_cp else [[]]

                merged_results: list[dict] = []
                merged_findings: list[dict] = []

                for batch_idx, batch_cps in enumerate(batches):
                    cp_ids = [cp.get("id","") for cp in batch_cps]
                    logger.info("  batch %d/%d: checkpoints %s", batch_idx + 1, len(batches), cp_ids)
                    batch_unit = dict(unit, checkpoints=batch_cps)
                    prompt = _assemble_prompt(
                        unit=batch_unit,
                        clinical_intent=clinical_intent,
                        logic_notes=logic_notes,
                        section_texts=section_texts,
                        fact_data=fact_data,
                        unit_fact_pack=unit_fact_pack,
                    )
                    llm_response = _call_llm(prompt, batch_unit, settings)
                    parsed = _parse_review_response(llm_response, batch_unit, review_type, unit_idx,
                                                   checkpoints=batch_cps)
                    batch_results = parsed.get("results") or []
                    batch_findings = parsed.get("findings") or []
                    logger.info("  batch %d/%d done: %d results, %d findings (parsed_ok=%s)",
                                batch_idx + 1, len(batches), len(batch_results), len(batch_findings), parsed.get("parsed_ok"))
                    merged_results.extend(batch_results)
                    merged_findings.extend(batch_findings)

                # Second-pass confirmation for two categories:
                # A. insufficient_info with substantive reasoning → might be fail
                # B. pass/na on high-severity checkpoints → might be false negative
                cp_lookup = {cp.get("id",""): cp for cp in all_cp}

                suspicious: list[tuple[dict, str]] = []  # (result_dict, reason)

                # Category A: insufficient_info with real content
                for r in merged_results:
                    if r.get("result") != "insufficient_info":
                        continue
                    reasoning = r.get("reasoning") or ""
                    if len(reasoning) < 20:
                        continue
                    # Broader keyword detection
                    if any(kw in reasoning[:200] for kw in
                           ("结论", "人话解释", "判定依据", "病历具体情况",
                            "未", "不", "停用", "存在", "出现", "但", "建议",
                            "缺乏", "疗程", "调整", "中断", "恢复")):
                        suspicious.append((r, "insufficient_with_content"))

                # Category B: pass/na on severity=严重不合理 checkpoints
                result_by_id = {str(r.get("id","")): r for r in merged_results}
                for cp in all_cp:
                    cp_id = cp.get("id", "")
                    cp_severity = cp.get("severity", "")
                    if cp_severity != "严重不合理":
                        continue
                    r = result_by_id.get(cp_id)
                    if r and r.get("result") in ("pass", "na"):
                        suspicious.append((r, "high_severity_pass"))

                if suspicious and not (settings.llm_mock_mode or not settings.llm_api_key):
                    # Dedupe by cp_id
                    seen_ids: set[str] = set()
                    deduped: list[tuple[dict, str]] = []
                    for s, reason in suspicious:
                        sid = s.get("id", "")
                        if sid not in seen_ids:
                            seen_ids.add(sid)
                            deduped.append((s, reason))
                    suspicious = deduped

                    logger.info("  second-pass: %d suspicious results to confirm", len(suspicious))
                    import httpx
                    for sus, reason in suspicious:
                        cp_id = sus.get("id", "")
                        cp_info = cp_lookup.get(cp_id, {})
                        old_result = sus.get("result", "")

                        # Build context summary for confirmation (truncated to avoid token bloat)
                        _ctx_sections = (section_texts or "")[:800]
                        _ctx_facts = (fact_data or "")[:400]
                        _ctx_block = ""
                        if _ctx_sections or _ctx_facts:
                            _ctx_block = "\n\n## 病历关键信息（供参考）\n"
                            if _ctx_facts:
                                _ctx_block += f"### 患者事实\n{_ctx_facts}\n"
                            if _ctx_sections:
                                _ctx_block += f"### 病历原文摘要\n{_ctx_sections}\n"

                        if reason == "insufficient_with_content":
                            confirm_prompt = (
                                "你之前对以下检查点判定为 insufficient_info（信息不足），但你的推理中提到了具体信息。\n\n"
                                f"检查点：{cp_info.get('check', cp_id)}\n\n"
                                f"你的推理：{sus.get('reasoning', '')}\n"
                                f"{_ctx_block}\n"
                                "请基于以上信息再次确认判定结果。回答 fail、insufficient_info 或 na。\n"
                                "- fail：病历中有相关信息且表明存在问题\n"
                                "- insufficient_info：病历中确实找不到相关信息\n"
                                "- na：该检查点不适用于本患者\n\n"
                                "只回答一个词：fail 或 insufficient_info 或 na"
                            )
                        else:
                            confirm_prompt = (
                                "你之前对以下高风险检查点判定为 pass（合理），请再次仔细确认。\n\n"
                                f"检查点（{cp_info.get('severity', '')}）：{cp_info.get('check', cp_id)}\n\n"
                                f"你的推理：{sus.get('reasoning', '')}\n"
                                f"{_ctx_block}\n"
                                "请基于以上病历信息再次确认：这个检查点在该患者的病历中确实没有问题吗？\n"
                                "- 如果确实没有问题，回答 pass\n"
                                "- 如果存在问题，回答 fail\n"
                                "- 如果不适用，回答 na\n\n"
                                "只回答一个词：pass 或 fail 或 na"
                            )

                        try:
                            resp = httpx.post(
                                f"{settings.llm_api_base}/chat/completions",
                                headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                                json={
                                    "model": "MiniMax-M2.5",
                                    "messages": [{"role": "user", "content": confirm_prompt}],
                                    "temperature": 0.0,
                                    "max_tokens": 50,
                                },
                                timeout=30.0,
                            )
                            resp.raise_for_status()
                            raw_answer = resp.json()["choices"][0]["message"]["content"].strip().lower()
                            # Extract result from free text (no JSON required)
                            import re
                            new_result = ""
                            for candidate in ("insufficient_info", "fail", "pass", "na"):
                                if candidate in raw_answer:
                                    new_result = candidate
                                    break
                            if not new_result:
                                logger.warning("  cp=%s: unrecognized confirmation answer: %s", cp_id, raw_answer[:50])
                                continue
                            if new_result != old_result:
                                logger.info("  cp=%s confirmed: %s → %s (reason=%s)", cp_id, old_result, new_result, reason)
                                sus["result"] = new_result
                                # Update corresponding finding if exists
                                for mf in merged_findings:
                                    if mf.get("_checkpoint_id") == cp_id:
                                        if new_result == "fail":
                                            mf["finding_type"] = "issue"
                                        elif new_result == "na":
                                            mf["finding_type"] = "na"
                                        break
                            else:
                                logger.info("  cp=%s confirmed: stays %s", cp_id, old_result)
                        except Exception as exc:
                            logger.warning("  second-pass failed for cp=%s: %s", cp_id, exc)

                # Validate completion against ALL checkpoints using merged results
                merged_parsed = {
                    "parsed_ok": True,
                    "results": merged_results,
                    "findings": merged_findings,
                }
                unit_findings = _validate_completion(
                    merged_parsed,
                    unit,  # original unit with all checkpoints
                    review_type,
                    unit_idx,
                    state,
                )

                # High-severity pass gate: severity=严重不合理 checkpoints
                # that returned pass must have substantive reasoning as evidence.
                # Otherwise downgrade to needs_plan (has reasoning) or insufficient (no reasoning).
                result_by_id = {str(r.get("id","")): r for r in merged_results}
                for cp in all_cp:
                    cp_id = str(cp.get("id", ""))
                    cp_severity = str(cp.get("severity", ""))
                    if cp_severity != "严重不合理":
                        continue
                    r = result_by_id.get(cp_id)
                    if not r or r.get("result") not in ("pass", "na"):
                        continue
                    reasoning = str(r.get("reasoning") or "").strip()
                    chart_quote = str(r.get("chart_quote") or "").strip()
                    has_chart_ref = bool(chart_quote) or "病历" in reasoning or "记录" in reasoning or "医嘱" in reasoning
                    if len(reasoning) < 20:
                        # No reasoning at all → insufficient
                        logger.info("  high-severity pass gate: cp=%s → insufficient (reasoning too short)", cp_id)
                        r["result"] = "insufficient_info"
                        unit_findings.append(_make_completion_finding(
                            unit_name=unit_name, review_type=review_type, unit_idx=unit_idx,
                            checkpoint_id=cp_id,
                            checkpoint_text=str(cp.get("check") or ""),
                            severity=cp_severity,
                            finding_type="insufficient_info",
                            reasoning_path="高危检查点判定为 pass 但未提供病历依据，降级为信息不足。",
                        ))
                    elif not has_chart_ref:
                        # Has reasoning but no chart reference → needs_plan
                        logger.info("  high-severity pass gate: cp=%s → needs_plan (no chart ref)", cp_id)
                        r["result"] = "fail"
                        unit_findings.append({
                            "finding_type": "needs_plan",
                            "risk_level": _severity_to_risk(cp_severity),
                            "title": f"[{unit_name}] {cp_id}: {str(cp.get('check',''))[:60]}",
                            "reasoning_path": f"{reasoning}\n\n[降级说明] 高危检查点判定为 pass 但未引用病历原文，降级为待核验。",
                            "recommendation": "请核实该检查点在病历中的具体情况。",
                            "trigger_conditions": [{"checkpoint_id": cp_id, "check": str(cp.get("check","")), "severity": cp_severity}],
                            "evidence_queries": [],
                            "dedupe_key": f"{unit_name}::{cp_id}",
                            "review_type": review_type,
                            "_source_unit": unit_name,
                            "_source_unit_idx": unit_idx,
                            "_checkpoint_id": cp_id,
                            "_checkpoint_severity": cp_severity,
                            "_checkpoint_evidence": "",
                        })

                all_findings.extend(unit_findings)
            else:
                # summary / education → single call, no batching needed
                prompt = _assemble_prompt(
                    unit=unit,
                    clinical_intent=clinical_intent,
                    logic_notes=logic_notes,
                    section_texts=section_texts,
                    fact_data=fact_data,
                    unit_fact_pack=unit_fact_pack,
                )
                llm_response = _call_llm(prompt, unit, settings)
                doc_output = _parse_document_response(llm_response, unit, review_type, unit_idx)
                if doc_output:
                    doc_output = _validate_document_completion(doc_output, unit, state)
                    report_sections.append(doc_output)

    duration_ms = int((time.monotonic() - t0) * 1000)
    logger.info("Platform reasoning completed: %d findings, %d report sections in %dms",
                len(all_findings), len(report_sections), duration_ms)

    if executed_platform_review:
        state["platform_reasoning_executed"] = True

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


def _build_unit_fact_pack(unit: dict, patient_facts: dict, clinical_facts: dict, state: dict) -> str:
    """Build a stable, structured fact pack for this unit.

    This combines:
    1. Core timeline facts (medication_timeline, medication_changes, adverse_events)
    2. Derived views (if available)
    3. Key patient facts selected by unit's fact_selectors

    The fact pack is shared across all batches within this unit,
    ensuring consistent context for checkpoint evaluation.
    """
    parts: list[str] = []

    # Medication timeline
    timeline = patient_facts.get("medication_timeline") or []
    if timeline:
        tl_lines = []
        for entry in timeline:
            line = f"- {entry.get('time', '?')} {entry.get('drug_name', '?')}: {entry.get('action', '?')}"
            if entry.get("dose"):
                line += f" ({entry['dose']})"
            if entry.get("reason"):
                line += f" 原因：{entry['reason']}"
            tl_lines.append(line)
        parts.append("### 用药时间线\n" + "\n".join(tl_lines))

    # Medication changes
    changes = patient_facts.get("medication_changes") or []
    if changes:
        ch_lines = []
        for mc in changes:
            if isinstance(mc, dict):
                line = f"- {mc.get('time', '?')} {mc.get('drug_name', '?')} → {mc.get('change_type', '?')}"
                if mc.get("reason"):
                    line += f"（{mc['reason']}）"
                if mc.get("source_quote"):
                    line += f" 「{mc['source_quote'][:50]}」"
                ch_lines.append(line)
        if ch_lines:
            parts.append("### 用药变更事件\n" + "\n".join(ch_lines))

    # Adverse events
    ae = patient_facts.get("adverse_events") or []
    if ae:
        ae_lines = []
        for event in ae:
            if isinstance(event, dict):
                line = f"- {event.get('time', '?')} {event.get('event', '?')}"
                if event.get("related_drug"):
                    line += f"（相关药物：{event['related_drug']}）"
                if event.get("action_taken"):
                    line += f" → {event['action_taken']}"
                ae_lines.append(line)
        if ae_lines:
            parts.append("### 不良事件\n" + "\n".join(ae_lines))

    # Discharge medications
    discharge_meds = patient_facts.get("discharge_medications") or []
    if discharge_meds:
        dm_lines = [f"- {m.get('name', '?')} {m.get('dose', '')} {m.get('frequency', '')}" for m in discharge_meds if isinstance(m, dict)]
        if dm_lines:
            parts.append("### 出院带药\n" + "\n".join(dm_lines))

    # Followup plan
    fp = patient_facts.get("followup_plan")
    if fp:
        parts.append(f"### 随访计划\n{fp}")

    # Core diagnoses
    diagnoses = patient_facts.get("diagnoses") or []
    if diagnoses:
        parts.append("### 诊断\n" + "、".join(str(d) for d in diagnoses[:10]))

    # Derived views (if available in state)
    derived = state.get("derived_views") or {}
    for view_key in ("medication_timeline_draft", "risk_event_draft", "clinical_phase_draft"):
        view = derived.get(view_key)
        if view and isinstance(view, str) and len(view) > 10:
            parts.append(f"### {view_key}\n{view[:600]}")
        elif view and isinstance(view, dict):
            parts.append(f"### {view_key}\n{json.dumps(view, ensure_ascii=False)[:600]}")

    return "\n\n".join(parts) if parts else ""


def _assemble_prompt(
    *,
    unit: dict,
    clinical_intent: str,
    logic_notes: str,
    section_texts: str,
    fact_data: str,
    unit_fact_pack: str = "",
) -> str:
    """Assemble the complete LLM prompt for one reasoning unit."""
    unit_type = unit.get("unit_type", "review")
    system_template = unit.get("system_template") or ""
    task_template = unit.get("task_template") or ""
    policy_notes = unit.get("policy_notes") or ""
    checkpoints = unit.get("checkpoints") or []
    completion_policy = unit.get("completion_policy") or {}
    require_chart_quote = bool(completion_policy.get("all_checkpoints_required"))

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

    # Three-section input: stable facts → patient info → case text
    if unit_fact_pack:
        parts.append(f"## 已提取的稳定事实（优先参考）\n{unit_fact_pack}")

    if fact_data:
        parts.append(f"## 患者基本信息\n{fact_data}")

    if section_texts:
        parts.append(f"## 病历原文（用于补充验证）\n{section_texts}")

    # Output format — judgement atoms (code maps to final result)
    if unit_type == "review":
        parts.append(
            "## 输出要求\n"
            '返回 JSON 对象 {"results": [...]}\n'
            "results 数组中每项包含：\n"
            '- "id": 检查点编号（必须与上方检查点列表中的编号完全一致）\n'
            '- "has_relevant_chart_info": true/false — 病历中是否存在与该检查点相关的信息\n'
            '- "issue_detected": true/false — 是否发现问题（未执行、未评估、不符合指南等）\n'
            '- "not_applicable": true/false — 该检查点是否不适用于本患者\n'
            '- "chart_quote": 病历中相关的原文记录（尽量完整引用），找不到写空字符串\n'
            '- "reasoning": 判定理由，格式须为：\n'
            "  结论：一句话结论\n"
            "  人话解释：通俗解释判定原因\n"
            "  判定依据：病历事实与指南/规范的对照分析\n"
            "  病历具体情况：相关的病历原文摘录\n"
            '- "recommendation": 如果存在问题，给出处理建议（不超过100字），无问题写空字符串\n'
            '- "severity": 严重程度\n'
            '- "kb_query_hints": 用于检索指南的关键词（1-3个短语），有问题时必填\n\n'
            "重要原则：\n"
            "- has_relevant_chart_info：只要在病历/稳定事实中找到了与该检查点相关的任何信息，就回答 true\n"
            "- issue_detected：如果找到了信息且信息表明存在问题，就回答 true\n"
            "- not_applicable：如果该检查点对本患者不适用（如非房颤患者的抗凝检查），回答 true\n"
            "- 不得编造病历中不存在的信息\n"
            "- 只返回 JSON"
        )
    elif unit_type == "summary":
        summary_requirement = (
            '返回 JSON 对象 {"title": "...", "sections": [...], "summary": "..."}\n'
            "sections 数组中每项有 heading 和 content。"
        )
        if require_chart_quote:
            summary_requirement += '\nsections 每项还必须包含 "evidence_quote"，填写对应的病历原文短句。'
        parts.append(
            "## 输出要求\n"
            f"{summary_requirement}\n"
            "内容必须基于病历实际记录。只返回 JSON。"
        )
    else:
        education_requirement = (
            '返回 JSON 对象 {"title": "...", "body": "...", "key_points": [...], "safety_warnings": [...]}'
        )
        if require_chart_quote:
            education_requirement = (
                '返回 JSON 对象 {"title": "...", "body": "...", "key_points": [...], '
                '"safety_warnings": [...], "source_quotes": [...]}'
            )
        parts.append(
            "## 输出要求\n"
            f"{education_requirement}\n"
            "语言通俗易懂。只返回 JSON。"
        )

    return "\n\n".join(parts)


def _call_llm(prompt: str, unit: dict, settings: Any) -> str:
    """Call LLM with assembled prompt. Returns raw response text."""
    if not settings.llm_enabled or settings.llm_mock_mode or not settings.llm_api_key:
        checkpoints = unit.get("checkpoints") or []
        policy = unit.get("completion_policy") or {}
        require_chart_quote = bool(policy.get("all_checkpoints_required"))
        if checkpoints:
            mock_results = [
                {"id": cp.get("id", ""), "has_relevant_chart_info": True, "issue_detected": False, "not_applicable": False,
                 "chart_quote": "mock", "reasoning": "结论：mock模式\n人话解释：mock模式", "recommendation": "", "severity": cp.get("severity", "")}
                for cp in checkpoints
            ]
            return json.dumps({"results": mock_results}, ensure_ascii=False)
        if unit.get("unit_type") == "education":
            mock_doc: dict[str, Any] = {
                "title": "Mock",
                "body": "mock模式",
                "key_points": ["按时服药"],
                "safety_warnings": ["注意观察不良反应"],
            }
            if require_chart_quote:
                mock_doc["source_quotes"] = ["病历原文示例"]
            return json.dumps(mock_doc, ensure_ascii=False)
        mock_sections = [{"heading": "用药概况", "content": "mock模式"}]
        if require_chart_quote:
            mock_sections[0]["evidence_quote"] = "病历原文示例"
        return json.dumps({"title": "Mock", "sections": mock_sections, "summary": "mock模式"}, ensure_ascii=False)

    import httpx
    try:
        response = httpx.post(
            f"{settings.llm_api_base}/chat/completions",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            json={
                "model": "MiniMax-M2.5",
                "messages": [
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.0,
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


def _parse_review_response(raw: str, unit: dict, review_type: str, unit_idx: int,
                           checkpoints: list[dict] | None = None) -> dict[str, Any]:
    """Parse LLM response into normalized review results and emitted findings."""
    unit_name = unit.get("unit_name", "")
    checkpoint_lookup = {
        str(cp.get("id") or "").strip(): cp
        for cp in (checkpoints or [])
        if str(cp.get("id") or "").strip()
    }

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Failed to parse LLM response for unit '%s'", unit_name)
        return {
            "parsed_ok": False,
            "results": [],
            "findings": [{
                "finding_type": "issue",
                "risk_level": "high",
                "title": f"[{unit_name}] LLM 输出解析失败",
                "reasoning_path": f"LLM 返回内容无法解析: {raw[:200]}",
                "review_type": review_type,
                "_source_unit": unit_name,
            }],
        }

    if isinstance(data, dict) and "_error" in data:
        return {
            "parsed_ok": False,
            "results": [],
            "findings": [{
                "finding_type": "issue",
                "risk_level": "high",
                "title": f"[{unit_name}] LLM 调用失败",
                "reasoning_path": str(data["_error"]),
                "review_type": review_type,
                "_source_unit": unit_name,
            }],
        }

    # Extract results array from JSON object
    items = []
    if isinstance(data, dict):
        items = data.get("results") or data.get("checkpoints") or []
    elif isinstance(data, list):
        items = data

    logger.info(
        "Unit '%s' LLM response: %d items, ids=%s",
        unit_name, len(items),
        [str(item.get("id", "")) for item in items[:8] if isinstance(item, dict)],
    )

    normalized_results: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        cp_id = str(item.get("id", "")).strip()
        cp_info = checkpoint_lookup.get(cp_id, {})
        cp_check = str(cp_info.get("check") or "").strip()
        cp_severity = str(item.get("severity") or cp_info.get("severity") or "").strip()

        # Extract fields
        reasoning = str(item.get("reasoning") or item.get("detail") or "").strip()
        recommendation = str(item.get("recommendation") or "").strip()
        chart_quote = str(item.get("chart_quote") or "").strip()

        # Judgement atoms → deterministic result mapping
        has_chart_info = item.get("has_relevant_chart_info")
        issue_detected = item.get("issue_detected")
        not_applicable = item.get("not_applicable")

        if has_chart_info is not None:
            # New judgement atoms format — code determines result
            if not_applicable:
                result = "na"
            elif not has_chart_info:
                result = "insufficient_info"
            elif issue_detected:
                result = "fail"
            else:
                result = "pass"
        else:
            # Legacy format fallback — direct result field
            result = str(item.get("result", "")).strip().lower()
            # Legacy consistency fix
            if result == "insufficient_info" and reasoning:
                reasoning_check = reasoning[:120]
                _issue_keywords = (
                    "不合理", "严重不合理", "不符合", "未按", "存在治疗缺陷",
                    "未评估", "未进行", "未记录", "未给予", "未启动", "未调整",
                    "未识别", "未包含", "漏诊", "漏治", "缺失", "中断",
                    "不应使用", "不应继续", "存在问题", "存在漏",
                )
                if any(kw in reasoning_check for kw in _issue_keywords):
                    logger.info("Correcting result for cp=%s: insufficient_info → fail (reasoning says: %s)", cp_id, reasoning_check[:50])
                    result = "fail"

        kb_query_hints = item.get("kb_query_hints") or []
        if isinstance(kb_query_hints, str):
            kb_query_hints = [kb_query_hints]

        normalized = {
            "id": cp_id,
            "result": result,
            "reasoning": reasoning,
            "recommendation": recommendation,
            "severity": cp_severity,
        }
        normalized_results.append(normalized)
        if result in ("pass", "na"):
            continue

        # Build title from checkpoint text
        title_text = cp_check or reasoning[:60] if reasoning else cp_id
        findings.append({
            "finding_type": "issue" if result == "fail" else "insufficient_info",
            "risk_level": _severity_to_risk(cp_severity),
            "title": f"[{unit_name}] {cp_id}: {title_text}",
            "reasoning_path": reasoning,
            "recommendation": recommendation,
            "trigger_conditions": [{"checkpoint_id": cp_id, "check": cp_check, "severity": cp_severity}],
            "evidence_queries": [str(h) for h in kb_query_hints if str(h).strip()],
            "dedupe_key": f"{unit_name}::{cp_id}",
            "review_type": review_type,
            "_source_unit": unit_name,
            "_source_unit_idx": unit_idx,
            "_checkpoint_id": cp_id,
            "_checkpoint_severity": cp_severity,
            "_checkpoint_evidence": "",
        })

    return {
        "parsed_ok": True,
        "results": normalized_results,
        "findings": findings,
    }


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


def _validate_document_completion(doc_output: dict[str, Any], unit: dict, state: GraphState) -> dict[str, Any]:
    """Validate summary/education output against basic completion policy."""
    policy = unit.get("completion_policy") or {}
    min_sections = max(1, int(policy.get("min_output_sections") or 1))
    require_chart_quote = bool(policy.get("all_checkpoints_required"))

    if doc_output.get("error"):
        return doc_output

    output = doc_output.get("output")
    if not isinstance(output, dict):
        doc_output["error"] = "文档输出不是有效 JSON 对象"
        return doc_output

    sections = output.get("sections")
    actual_sections = 0
    if isinstance(sections, list):
        actual_sections = sum(
            1
            for item in sections
            if isinstance(item, dict) and (str(item.get("heading") or "").strip() or str(item.get("content") or "").strip())
        )

    if actual_sections < min_sections:
        unit_name = str(unit.get("unit_name") or "")
        doc_output["error"] = (
            f"输出章节数不足：要求至少 {min_sections} 个章节，实际仅 {actual_sections} 个。"
        )
        state.setdefault("warnings", []).append({
            "node": "run_reasoning_units",
            "message": f"document unit {unit_name} produced only {actual_sections} sections (< {min_sections})",
        })

    if require_chart_quote and not _document_output_has_chart_quotes(output):
        unit_name = str(unit.get("unit_name") or "")
        error_text = "输出未包含病历原文引用，未满足“必须引用病历原文”策略。"
        if doc_output.get("error"):
            doc_output["error"] = f"{doc_output['error']} {error_text}".strip()
        else:
            doc_output["error"] = error_text
        state.setdefault("warnings", []).append({
            "node": "run_reasoning_units",
            "message": f"document unit {unit_name} missing chart citations required by policy",
        })

    return doc_output


def _document_output_has_chart_quotes(output: dict[str, Any]) -> bool:
    """Check whether a document output contains explicit chart quote fields."""
    if not isinstance(output, dict):
        return False

    direct_quote_keys = ("evidence_quote", "source_quote", "chart_quote")
    for key in direct_quote_keys:
        if str(output.get(key) or "").strip():
            return True

    source_quotes = output.get("source_quotes")
    if isinstance(source_quotes, list) and any(str(item or "").strip() for item in source_quotes):
        return True

    sections = output.get("sections")
    if isinstance(sections, list):
        populated_sections = [
            item
            for item in sections
            if isinstance(item, dict) and (str(item.get("heading") or "").strip() or str(item.get("content") or "").strip())
        ]
        if populated_sections and all(
            any(str(item.get(key) or "").strip() for key in direct_quote_keys)
            for item in populated_sections
        ):
            return True

    return False


def _validate_completion(
    parsed_review: dict[str, Any],
    unit: dict,
    review_type: str,
    unit_idx: int,
    state: GraphState,
) -> list[dict]:
    """Validate review-unit output against completion_policy."""
    policy = unit.get("completion_policy") or {}
    checkpoints = unit.get("checkpoints") or []
    unit_name = unit.get("unit_name", "")
    findings = list(parsed_review.get("findings") or [])
    raw_results = list(parsed_review.get("results") or [])

    if not parsed_review.get("parsed_ok", False):
        return findings

    results_by_id = {
        str(item.get("id") or "").strip(): item
        for item in raw_results
        if str(item.get("id") or "").strip()
    }
    findings_by_cp = {
        str(item.get("_checkpoint_id") or "").strip(): item
        for item in findings
        if str(item.get("_checkpoint_id") or "").strip()
    }

    if policy.get("all_checkpoints_required") and checkpoints:
        cp_ids = [str(cp.get("id") or "").strip() for cp in checkpoints]
        matched = [cid for cid in cp_ids if cid in results_by_id]
        missing = [cid for cid in cp_ids if cid and cid not in results_by_id]
        logger.info(
            "Unit '%s' completion check: %d checkpoints, %d matched, %d missing. "
            "checkpoint_ids=%s, result_ids=%s",
            unit_name, len(cp_ids), len(matched), len(missing),
            cp_ids[:5], list(results_by_id.keys())[:5],
        )
        for cp in checkpoints:
            cp_id = str(cp.get("id") or "").strip()
            if not cp_id or cp_id in results_by_id:
                continue
            missing_finding = _make_completion_finding(
                unit_name=unit_name,
                review_type=review_type,
                unit_idx=unit_idx,
                checkpoint_id=cp_id,
                checkpoint_text=str(cp.get("check") or ""),
                severity=str(cp.get("severity") or ""),
                finding_type="insufficient_info" if policy.get("allow_insufficient_info", True) else "issue",
                reasoning_path="LLM 未返回该检查点的判定结果，未满足“所有检查点必须回答”策略。",
            )
            if not policy.get("allow_insufficient_info", True):
                missing_finding["blocked"] = True
                state.setdefault("flags", {})["blocked"] = True
                state.setdefault("warnings", []).append({
                    "node": "run_reasoning_units",
                    "message": f"unit {unit_name} checkpoint {cp_id} missing and policy forbids insufficient_info",
                })
            findings.append(missing_finding)

    if not policy.get("allow_insufficient_info", True):
        for result in raw_results:
            if str(result.get("result") or "").strip().lower() != "insufficient_info":
                continue
            cp_id = str(result.get("id") or "").strip()
            finding = findings_by_cp.get(cp_id)
            if finding is None:
                finding = _make_completion_finding(
                    unit_name=unit_name,
                    review_type=review_type,
                    unit_idx=unit_idx,
                    checkpoint_id=cp_id,
                    checkpoint_text="",
                    severity=str(result.get("severity") or ""),
                    finding_type="issue",
                    reasoning_path="该检查点被标记为信息不足，但当前单元策略不允许信息不足判定。",
                )
                findings.append(finding)
                findings_by_cp[cp_id] = finding
            else:
                finding["finding_type"] = "issue"
                finding["reasoning_path"] = (
                    f"{finding.get('reasoning_path') or ''} 当前单元策略不允许信息不足判定。"
                ).strip()
            finding["blocked"] = True
            state.setdefault("flags", {})["blocked"] = True
            state.setdefault("warnings", []).append({
                "node": "run_reasoning_units",
                "message": f"unit {unit_name} checkpoint {cp_id} returned insufficient_info but policy forbids it",
            })

    allow_insufficient = bool(policy.get("allow_insufficient_info", True))
    missing_evidence_action = str(policy.get("missing_evidence_action") or "block").strip().lower()
    if missing_evidence_action == "downgrade_to_insufficient" and not allow_insufficient:
        missing_evidence_action = "block"
    for result in raw_results:
        if str(result.get("result") or "").strip().lower() != "fail":
            continue
        cp_id = str(result.get("id") or "").strip()
        # Check for chart evidence: legacy "evidence" field or "病历具体情况" in reasoning
        evidence = str(result.get("evidence") or "").strip()
        reasoning_text = str(result.get("reasoning") or "").strip()
        has_chart_ref = bool(evidence) or "病历具体情况" in reasoning_text
        if has_chart_ref:
            continue
        finding = findings_by_cp.get(cp_id)
        if finding is None:
            finding = _make_completion_finding(
                unit_name=unit_name,
                review_type=review_type,
                unit_idx=unit_idx,
                checkpoint_id=cp_id,
                checkpoint_text="",
                severity=str(result.get("severity") or ""),
                finding_type="issue",
                reasoning_path="该检查点判定为 fail，但未引用病历原文作为证据。",
            )
            findings.append(finding)
            findings_by_cp[cp_id] = finding
        if missing_evidence_action == "downgrade_to_insufficient":
            finding["finding_type"] = "insufficient_info"
            finding["risk_level"] = "low"
            finding["blocked"] = False
            finding["evidence_queries"] = []
            finding["reasoning_path"] = (
                f"{finding.get('reasoning_path') or ''} 因缺少病历原文证据，已按策略降级为信息不足。"
            ).strip()
        else:
            finding["blocked"] = True
            state.setdefault("flags", {})["blocked"] = True
            state.setdefault("warnings", []).append({
                "node": "run_reasoning_units",
                "message": f"unit {unit_name} checkpoint {cp_id} failed without chart evidence and was blocked by policy",
            })
            finding["reasoning_path"] = (
                f"{finding.get('reasoning_path') or ''} 因缺少病历原文证据，已按策略标记为 blocked。"
            ).strip()

    return findings


def _make_completion_finding(
    *,
    unit_name: str,
    review_type: str,
    unit_idx: int,
    checkpoint_id: str,
    checkpoint_text: str,
    severity: str,
    finding_type: str,
    reasoning_path: str,
) -> dict[str, Any]:
    detail = checkpoint_text or "检查点执行不完整"
    return {
        "finding_type": finding_type,
        "risk_level": _severity_to_risk(severity),
        "title": f"[{unit_name}] {checkpoint_id}: {detail}",
        "reasoning_path": reasoning_path,
        "trigger_conditions": [{"checkpoint_id": checkpoint_id, "check": checkpoint_text}],
        "evidence_queries": [],
        "review_type": review_type,
        "_source_unit": unit_name,
        "_source_unit_idx": unit_idx,
        "_checkpoint_id": checkpoint_id,
        "_checkpoint_severity": severity,
        "_checkpoint_evidence": "",
    }


def _severity_to_risk(severity: str) -> str:
    """Convert Chinese severity label to risk level."""
    s = str(severity).strip()
    if "严重" in s:
        return "high"
    if "不合理" in s:
        return "medium"
    return "low"
