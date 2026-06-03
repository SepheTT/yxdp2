from __future__ import annotations

import re
from typing import Any

from app.graph.state import GraphState
from app.llm.client import get_llm_client
from app.llm.structured_output import ChartQc0603ReviewResult
from app.services.chart_qc_0603_medical_record_map_service import (
    CHART_QC_0603_CONTRACT_ID,
    CHART_QC_0603_RESULT_SCHEMA_VERSION,
    build_medical_record_map_from_sections,
    load_current_medical_record_map,
    persist_current_medical_record_map,
)
from app.services.document_section_service import compute_section_schema_hash, get_cached_document_sections


MAX_RULES_PER_LLM_CALL = 3
MAX_CONTEXT_DOCS = 8
MAX_DOC_PREVIEW_CHARS = 1800


def _compact(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip()


def _display_text(value: Any) -> str:
    return "\n".join(line.strip() for line in str(value or "").splitlines() if line.strip())


def _clean_preview_text(value: Any) -> str:
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    text = re.sub(r"[#|]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _chunks(items: list[dict[str, Any]], size: int) -> list[list[dict[str, Any]]]:
    return [items[index:index + size] for index in range(0, len(items), size)]


def _0603_review_type(state: GraphState) -> str:
    for review_type, authoring in (state.get("skill_authoring_bundle") or {}).items():
        facts_contract = (authoring or {}).get("facts_contract") if isinstance(authoring, dict) else {}
        if str((facts_contract or {}).get("contract_id") or "") == CHART_QC_0603_CONTRACT_ID:
            return str(review_type)
    review_types = state.get("review_types") or []
    return str(review_types[0]) if review_types else "chart_qc_case_review"


def _0603_authoring(state: GraphState) -> tuple[str, dict[str, Any]]:
    review_type = _0603_review_type(state)
    authoring = (state.get("skill_authoring_bundle") or {}).get(review_type)
    return review_type, authoring if isinstance(authoring, dict) else {}


def _0603_rules(state: GraphState, authoring: dict[str, Any]) -> list[dict[str, Any]]:
    catalog = authoring.get("rules_catalog") if isinstance(authoring.get("rules_catalog"), dict) else {}
    rules = catalog.get("rules") if isinstance(catalog, dict) else None
    if isinstance(rules, list) and rules:
        return [rule for rule in rules if isinstance(rule, dict)]
    for dsl in (state.get("skill_dsl_bundle") or {}).values():
        if isinstance(dsl, dict) and isinstance(dsl.get("rules"), list):
            return [rule for rule in dsl.get("rules") or [] if isinstance(rule, dict)]
    return []


def _section_text_by_index(document_sections: dict[str, Any]) -> dict[int, str]:
    result: dict[int, str] = {}
    for section in document_sections.get("section_files") or []:
        if not isinstance(section, dict):
            continue
        try:
            index = int(section.get("index"))
        except (TypeError, ValueError):
            continue
        result[index] = str(section.get("text") or "")
    return result


def _doc_text_by_id(medical_record_map: dict[str, Any], document_sections: dict[str, Any]) -> dict[str, str]:
    section_text = _section_text_by_index(document_sections)
    result: dict[str, str] = {}
    for doc in medical_record_map.get("documents") or []:
        if not isinstance(doc, dict):
            continue
        doc_id = str(doc.get("doc_id") or "")
        if not doc_id:
            continue
        try:
            section_index = int(doc.get("source_section_index"))
        except (TypeError, ValueError):
            section_index = -1
        result[doc_id] = section_text.get(section_index, "")
    return result


def _inventory_by_label(medical_record_map: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("label") or ""): item
        for item in medical_record_map.get("document_inventory") or []
        if isinstance(item, dict) and str(item.get("label") or "").strip()
    }


def _load_cached_sections_for_map(
    conn: Any,
    *,
    case_id: str,
    case_version: int,
    schema_hash: str,
) -> dict[str, Any] | None:
    if not case_id or not schema_hash:
        return None
    try:
        cached = get_cached_document_sections(
            conn,
            case_id=case_id,
            case_version=case_version,
            section_schema_hash=schema_hash,
        )
        if cached:
            sections = cached.get("sections")
            return sections if isinstance(sections, dict) else None
    except Exception:
        return None
    return None


def ensure_current_medical_record_map(state: GraphState, conn: Any) -> GraphState:
    case_id = str(state.get("case_id") or "").strip()
    case_version = int(state.get("case_version") or 1)
    run_id = str(state.get("run_id") or "")
    runtime_options = state.get("runtime_options") or {}
    rebuild = bool(runtime_options.get("rebuild_medical_record_map"))

    review_type, authoring = _0603_authoring(state)
    section_schema = authoring.get("section_schema") if isinstance(authoring.get("section_schema"), dict) else {}
    facts_contract = authoring.get("facts_contract") if isinstance(authoring.get("facts_contract"), dict) else {}
    schema_hash = compute_section_schema_hash(section_schema, facts_contract)

    if case_id and not rebuild:
        current = load_current_medical_record_map(conn, case_id=case_id)
        if current and current.get("status") == "ready" and isinstance(current.get("map_json"), dict):
            medical_record_map = dict(current["map_json"])
            if str(medical_record_map.get("contract_id") or "") == CHART_QC_0603_CONTRACT_ID:
                state["chart_qc_0603_medical_record_map"] = medical_record_map
                state.setdefault("warnings", []).extend(current.get("warnings") or [])
                return state

    bundle = (state.get("document_sections_bundle") or {}).get(review_type)
    if not isinstance(bundle, dict):
        message = "0603 未取得可用文书切分结果，无法生成病历地图。"
        state.setdefault("warnings", []).append({"node": "chart_qc_0603", "type": "medical_record_map_missing_sections", "message": message})
        if case_id:
            persist_current_medical_record_map(
                conn,
                case_id=case_id,
                status="failed",
                map_json={},
                warnings=[{"code": "missing_document_sections", "message": message}],
                source_run_id=run_id or None,
                updated_by_user_id=str(state.get("user_id") or "") or None,
                error_text=message,
            )
        state["chart_qc_0603_medical_record_map"] = {
            "schema_version": "chart_qc_0603_medical_record_map_v1",
            "case_id": case_id,
            "case_version": case_version,
            "contract_id": CHART_QC_0603_CONTRACT_ID,
            "section_schema_hash": schema_hash,
            "documents": [],
            "document_inventory": [],
            "warnings": [{"code": "missing_document_sections", "message": message}],
        }
        return state

    source = "rebuilt" if rebuild else "generated"
    medical_record_map, warnings = build_medical_record_map_from_sections(
        case_id=case_id,
        case_version=case_version,
        run_id=run_id,
        section_schema_hash=schema_hash,
        section_schema=section_schema,
        document_sections=bundle,
        source=source,
    )
    if case_id:
        persist_current_medical_record_map(
            conn,
            case_id=case_id,
            status="ready",
            map_json=medical_record_map,
            warnings=warnings,
            source_run_id=run_id or None,
            updated_by_user_id=str(state.get("user_id") or "") or None,
        )
    state["chart_qc_0603_medical_record_map"] = medical_record_map
    if warnings:
        state.setdefault("warnings", []).extend({"node": "chart_qc_0603", **warning} for warning in warnings)
    return state


def _rule_code(rule: dict[str, Any]) -> str:
    return str(rule.get("rule_code") or rule.get("code") or "").strip()


def _is_default_pass(rule: dict[str, Any]) -> bool:
    return bool(rule.get("default_pass")) or not str(rule.get("check_rule") or rule.get("rule_requirement") or rule.get("rule_name") or "").strip()


def _default_pass_result(rule: dict[str, Any]) -> dict[str, Any]:
    code = _rule_code(rule)
    return {
        "code": code,
        "rule_code": code,
        "rule_title": str(rule.get("rule_title") or rule.get("source_name") or ""),
        "rule_requirement": "",
        "status": "pass",
        "summary": "默认符合：检查规则为空，本项未实际核查病历内容。",
        "reasoning": "Excel 规则表中该 CODE 对应的检查规则为空，0603 按配置直接返回符合。",
        "problem_items": [],
        "evidence_refs": [],
        "confidence": None,
        "source": "xlsx_blank_check_rule_default_pass_v1",
    }


def _llm_rule_payload(rule: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": _rule_code(rule),
        "name": str(rule.get("rule_title") or rule.get("source_name") or ""),
        "check_rule": str(rule.get("check_rule") or rule.get("rule_requirement") or rule.get("rule_name") or ""),
        "group_code": str(rule.get("rule_group_code") or ""),
        "group_name": str(rule.get("rule_group_name") or ""),
    }


def _rule_text_for_selection(rules: list[dict[str, Any]] | None) -> str:
    parts: list[str] = []
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        parts.extend(
            str(rule.get(key) or "")
            for key in ("rule_code", "code", "rule_title", "source_name", "check_rule", "rule_requirement", "rule_name", "rule_group_name")
        )
    return " ".join(parts)


def _desired_document_labels(rules: list[dict[str, Any]] | None) -> list[str]:
    text = _rule_text_for_selection(rules)
    labels: list[str] = []

    def add(*items: str) -> None:
        for item in items:
            if item not in labels:
                labels.append(item)

    if any(token in text for token in ("入院", "主诉", "现病史", "既往史", "体格检查")):
        add("入院记录", "首次病程记录", "病案首页")
    if any(token in text for token in ("出院", "出院医嘱", "复诊", "随访", "出院诊断")):
        add("出院记录", "医嘱单", "病案首页")
    if any(token in text for token in ("诊断", "漏诊", "误诊", "检查结果", "病理")):
        add("病案首页", "入院记录", "出院记录", "首次病程记录", "检查检验报告")
    if any(token in text for token in ("会诊", "急会诊")):
        add("会诊记录", "病程记录")
    if any(token in text for token in ("手术", "麻醉", "术前", "术后")):
        add("手术记录", "麻醉记录", "知情同意书", "手术安全核查记录", "病程记录")
    if any(token in text for token in ("操作", "有创", "穿刺")):
        add("有创诊疗操作记录", "手术记录", "知情同意书", "病程记录")
    if any(token in text for token in ("死亡", "抢救")):
        add("死亡记录", "死亡病例讨论记录", "抢救记录", "病程记录")
    if any(token in text for token in ("知情", "同意", "授权", "签字", "签名")):
        add("知情同意书", "授权委托书", "病程记录")
    if any(token in text for token in ("病程", "查房", "复制", "间隔")):
        add("首次病程记录", "日常病程记录", "上级医师查房记录")
    if any(token in text for token in ("首页", "住院天数", "入院时间", "出院时间")):
        add("病案首页")
    return labels


def _document_matches_label(doc: dict[str, Any], label: str) -> bool:
    display = _compact(doc.get("display_name"))
    section_type = _compact(doc.get("section_type"))
    normalized = _compact(label)
    if not normalized:
        return False
    if normalized in display or display in normalized:
        return True
    if label == "病程记录" and "病程记录" in display:
        return True
    if label == "检查检验报告" and ("检查" in display or "检验" in display or "报告" in display):
        return True
    return normalized in section_type


def _document_context(
    medical_record_map: dict[str, Any],
    *,
    doc_text: dict[str, str] | None = None,
    rules: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    desired_labels = _desired_document_labels(rules)
    source_docs = [doc for doc in medical_record_map.get("documents") or [] if isinstance(doc, dict)]
    if desired_labels:
        selected = [
            doc
            for doc in source_docs
            if any(_document_matches_label(doc, label) for label in desired_labels)
        ]
        if not selected:
            selected = source_docs
    else:
        selected = source_docs

    docs: list[dict[str, Any]] = []
    for doc in selected:
        if not isinstance(doc, dict):
            continue
        doc_id = str(doc.get("doc_id") or "")
        preview = str((doc_text or {}).get(doc_id) or doc.get("text_preview") or "")
        preview = _clean_preview_text(preview)
        if len(preview) > MAX_DOC_PREVIEW_CHARS:
            preview = preview[:MAX_DOC_PREVIEW_CHARS].rstrip() + "..."
        docs.append(
            {
                "doc_id": doc.get("doc_id"),
                "section_type": doc.get("section_type"),
                "display_name": doc.get("display_name"),
                "pages": doc.get("pages"),
                "char_count": doc.get("char_count"),
                "text_preview": preview,
            }
        )
        if len(docs) >= MAX_CONTEXT_DOCS:
            break
    return docs


def _medical_record_map_summary(medical_record_map: dict[str, Any], *, documents: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    selected_ids = {
        str(doc.get("doc_id") or "")
        for doc in documents or []
        if isinstance(doc, dict) and str(doc.get("doc_id") or "")
    }
    return {
        "schema_version": medical_record_map.get("schema_version"),
        "generated_at": medical_record_map.get("generated_at"),
        "section_schema_hash": medical_record_map.get("section_schema_hash"),
        "counts": medical_record_map.get("counts") or {},
        "possible_case_features": medical_record_map.get("possible_case_features") or {},
        "document_inventory": medical_record_map.get("document_inventory") or [],
        "documents": [
            {
                "doc_id": doc.get("doc_id"),
                "section_type": doc.get("section_type"),
                "display_name": doc.get("display_name"),
                "pages": doc.get("pages"),
                "char_count": doc.get("char_count"),
            }
            for doc in medical_record_map.get("documents") or []
            if isinstance(doc, dict)
            and (not selected_ids or str(doc.get("doc_id") or "") in selected_ids)
        ],
    }


def _quote_lands(quote: str, text: str) -> bool:
    compact_quote = _compact(quote)
    if not compact_quote:
        return False
    return compact_quote in _compact(text)


def _validate_evidence_refs(
    evidence_refs: list[dict[str, Any]],
    *,
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
) -> tuple[bool, list[dict[str, Any]], list[str]]:
    inventory = _inventory_by_label(medical_record_map)
    validated: list[dict[str, Any]] = []
    errors: list[str] = []
    for ref in evidence_refs:
        if not isinstance(ref, dict):
            errors.append("invalid_evidence_ref")
            continue
        source_kind = str(ref.get("source_kind") or "document_quote")
        if source_kind == "medical_record_map":
            label = str(ref.get("inventory_label") or "").strip()
            item = inventory.get(label)
            if not item:
                errors.append(f"inventory_label_not_found:{label}")
                continue
            if item.get("status") != "absent" or item.get("confidence_level") != "high":
                errors.append(f"inventory_absence_not_high_confidence:{label}")
                continue
            validated.append({**ref, "validated": True})
            continue
        doc_id = str(ref.get("doc_id") or "").strip()
        quote = str(ref.get("quote") or "").strip()
        if not doc_id or doc_id not in doc_text:
            errors.append(f"doc_id_not_found:{doc_id}")
            continue
        if not _quote_lands(quote, doc_text.get(doc_id, "")):
            errors.append(f"quote_not_found:{doc_id}")
            continue
        validated.append({**ref, "validated": True})
    return bool(validated), validated, errors


def _normalize_llm_result(
    item: dict[str, Any],
    *,
    rule_by_code: dict[str, dict[str, Any]],
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
) -> dict[str, Any]:
    code = str(item.get("code") or "").strip()
    rule = rule_by_code.get(code, {})
    status = str(item.get("status") or "review_needed").strip()
    if status not in {"pass", "issue", "na", "review_needed"}:
        status = "review_needed"
    evidence_refs = [ref for ref in item.get("evidence_refs") or [] if isinstance(ref, dict)]
    problem_items = [problem for problem in item.get("problem_items") or [] if isinstance(problem, dict)]
    top_landed, validated_refs, validation_errors = _validate_evidence_refs(
        evidence_refs,
        medical_record_map=medical_record_map,
        doc_text=doc_text,
    )
    validated_problem_items: list[dict[str, Any]] = []
    for index, problem in enumerate(problem_items):
        problem_refs = [ref for ref in problem.get("evidence_refs") or [] if isinstance(ref, dict)]
        problem_landed, problem_validated_refs, problem_errors = _validate_evidence_refs(
            problem_refs,
            medical_record_map=medical_record_map,
            doc_text=doc_text,
        )
        if problem_landed:
            validated_problem_items.append({**problem, "evidence_refs": problem_validated_refs})
            validated_refs.extend(problem_validated_refs)
        else:
            validation_errors.extend(f"problem_{index}:{error}" for error in problem_errors or ["missing_problem_evidence"])
    landed = top_landed or bool(validated_problem_items)
    if status == "issue" and (not validated_problem_items or not landed):
        status = "review_needed"
        item = {
            **item,
            "summary": "需复核：模型给出的缺陷证据无法落到当前病历地图或原文摘录，未自动判为明确缺陷。",
            "reasoning": "0603 要求 issue 必须有可验证证据；本条证据校验未通过。",
        }
    return {
        "code": code,
        "rule_code": code,
        "rule_title": str(rule.get("rule_title") or rule.get("source_name") or ""),
        "rule_requirement": str(rule.get("check_rule") or rule.get("rule_requirement") or rule.get("rule_name") or ""),
        "status": status,
        "summary": _display_text(item.get("summary") or ""),
        "reasoning": _display_text(item.get("reasoning") or ""),
        "problem_items": validated_problem_items if status == "issue" else [],
        "evidence_refs": validated_refs if status == "issue" else [],
        "confidence": item.get("confidence"),
        "source": "llm_structured_verified" if status == "issue" else "llm_structured",
        "evidence_validation_errors": validation_errors,
    }


def _review_needed_missing_result(rule: dict[str, Any], reason: str) -> dict[str, Any]:
    code = _rule_code(rule)
    return {
        "code": code,
        "rule_code": code,
        "rule_title": str(rule.get("rule_title") or rule.get("source_name") or ""),
        "rule_requirement": str(rule.get("check_rule") or rule.get("rule_requirement") or rule.get("rule_name") or ""),
        "status": "review_needed",
        "summary": reason,
        "reasoning": reason,
        "problem_items": [],
        "evidence_refs": [],
        "confidence": 0.0,
        "source": "0603_runner_fallback",
    }


def run_chart_qc_0603(state: GraphState, conn: Any) -> GraphState:
    review_type, authoring = _0603_authoring(state)
    rules = _0603_rules(state, authoring)
    medical_record_map = state.get("chart_qc_0603_medical_record_map") or {}
    document_sections = (state.get("document_sections_bundle") or {}).get(review_type)
    if not isinstance(document_sections, dict):
        schema_hash = str(medical_record_map.get("section_schema_hash") or "")
        document_sections = _load_cached_sections_for_map(
            conn,
            case_id=str(state.get("case_id") or ""),
            case_version=int(state.get("case_version") or 1),
            schema_hash=schema_hash,
        ) or {}
    doc_text = _doc_text_by_id(medical_record_map, document_sections)
    rule_by_code = {_rule_code(rule): rule for rule in rules if _rule_code(rule)}

    results: list[dict[str, Any]] = []
    llm_rules = []
    for rule in rules:
        if not _rule_code(rule):
            continue
        if _is_default_pass(rule):
            results.append(_default_pass_result(rule))
        else:
            llm_rules.append(rule)

    llm_errors: list[dict[str, Any]] = []

    def _llm_context(batch_rules: list[dict[str, Any]]) -> dict[str, Any]:
        expected_codes = [_rule_code(rule) for rule in batch_rules if _rule_code(rule)]
        documents = _document_context(medical_record_map, doc_text=doc_text, rules=batch_rules)
        return {
            "schema_version": CHART_QC_0603_RESULT_SCHEMA_VERSION,
            "expected_result_codes": expected_codes,
            "rules": [_llm_rule_payload(rule) for rule in batch_rules],
            "medical_record_map": _medical_record_map_summary(medical_record_map, documents=documents),
            "documents": documents,
            "policy": {
                "must_return_one_result_per_code": expected_codes,
                "issue_requires_landed_evidence": True,
                "unknown_or_unverified_must_be_review_needed": True,
                "name_is_display_only": True,
                "check_rule_is_executable_requirement": True,
            },
        }

    def _call_llm_batch(batch_rules: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
        raw, meta = get_llm_client().call_structured(
            task_name="chart_qc_0603_review",
            context=_llm_context(batch_rules),
            output_model=ChartQc0603ReviewResult,
            deterministic=True,
        )
        returned = {
            str(item.get("code") or "").strip(): item
            for item in raw.get("results") or []
            if isinstance(item, dict)
        }
        return returned, meta

    def _append_normalized_result(rule: dict[str, Any], item: dict[str, Any], meta: dict[str, Any]) -> None:
        normalized = _normalize_llm_result(
            item,
            rule_by_code=rule_by_code,
            medical_record_map=medical_record_map,
            doc_text=doc_text,
        )
        normalized["llm_meta"] = {"elapsed_ms": meta.get("elapsed_ms"), "model": meta.get("model") or meta.get("model_name")}
        results.append(normalized)

    for batch in _chunks(llm_rules, MAX_RULES_PER_LLM_CALL):
        try:
            returned, meta = _call_llm_batch(batch)
            missing_rules: list[dict[str, Any]] = []
            for rule in batch:
                code = _rule_code(rule)
                item = returned.get(code)
                if item:
                    _append_normalized_result(rule, item, meta)
                else:
                    missing_rules.append(rule)
            if missing_rules:
                try:
                    retry_returned, retry_meta = _call_llm_batch(missing_rules)
                    for rule in missing_rules:
                        code = _rule_code(rule)
                        retry_item = retry_returned.get(code)
                        if retry_item:
                            _append_normalized_result(rule, retry_item, retry_meta)
                        else:
                            results.append(_review_needed_missing_result(rule, "需复核：LLM 未返回该检查点的结构化结果。"))
                except Exception as exc:  # noqa: BLE001
                    llm_errors.append({"message": str(exc), "rule_codes": [_rule_code(rule) for rule in missing_rules], "retry": "missing_batch"})
                    for rule in missing_rules:
                        results.append(_review_needed_missing_result(rule, "需复核：LLM 调用失败，未自动判定。"))
        except Exception as exc:  # noqa: BLE001
            llm_errors.append({"message": str(exc), "rule_codes": [_rule_code(rule) for rule in batch]})
            for rule in batch:
                results.append(_review_needed_missing_result(rule, "需复核：LLM 调用失败，未自动判定。"))

    order = {code: index for index, code in enumerate(rule_by_code.keys())}
    results.sort(key=lambda item: order.get(str(item.get("code") or ""), 9999))
    counts = {
        "pass": sum(1 for item in results if item.get("status") == "pass"),
        "issue": sum(1 for item in results if item.get("status") == "issue"),
        "na": sum(1 for item in results if item.get("status") == "na"),
        "review_needed": sum(1 for item in results if item.get("status") == "review_needed"),
    }
    final_outcome = "issue" if counts["issue"] else "review_needed" if counts["review_needed"] else "ok"
    summary = (
        f"病历质控0603完成：符合 {counts['pass']} 项，问题 {counts['issue']} 项，"
        f"不适用 {counts['na']} 项，需复核 {counts['review_needed']} 项。"
    )
    chart_qc_0603_result = {
        "schema_version": CHART_QC_0603_RESULT_SCHEMA_VERSION,
        "result_schema_version": CHART_QC_0603_RESULT_SCHEMA_VERSION,
        "skill_code": "chart_qc_0603",
        "case_id": state.get("case_id"),
        "run_id": state.get("run_id"),
        "counts": counts,
        "final_outcome": final_outcome,
        "overall_summary": summary,
        "medical_record_map": _medical_record_map_summary(medical_record_map),
        "results": results,
        "llm_errors": llm_errors,
        "known_limits": [
            "0603 第一版采用 LLM-first；无可落地证据的缺陷会转为需复核。",
            "疑似文书锚词只用于把缺失降级为需复核，不用于判定文书存在或规则不符合。",
        ],
    }
    state["chart_qc_0603_result"] = chart_qc_0603_result
    state["result_schema_version"] = CHART_QC_0603_RESULT_SCHEMA_VERSION
    state["report"] = {
        "final_outcome": final_outcome,
        "overall_summary": summary,
        "overall_risk_level": "medium" if final_outcome == "issue" else "low",
        "findings": [],
    }
    return state
