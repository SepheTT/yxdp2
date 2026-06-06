from __future__ import annotations

import re
import time
from datetime import date, datetime
from difflib import SequenceMatcher
from typing import Any

from app.core.database import fetch_one
from app.graph.cancellation import ReviewRunCancelled
from app.graph.state import GraphState
from app.llm.client import get_llm_client
from app.llm.structured_output import ChartQc0603ReviewResult
from app.services.chart_qc_0603_medical_record_map_service import (
    CHART_QC_0603_CONTRACT_ID,
    CHART_QC_0603_RESULT_SCHEMA_VERSION,
    build_medical_record_map_with_llm,
    build_medical_record_map_from_sections,
    build_ocr_line_index,
    load_current_medical_record_map,
    persist_current_medical_record_map,
    text_from_ocr_range,
)
from app.services.document_section_service import compute_section_schema_hash, get_cached_document_sections


MAX_RULES_PER_LLM_CALL = 4
MAX_CONTEXT_DOCS = 12
MAX_DOC_PREVIEW_CHARS = 6000
MAX_TARGETED_SNIPPET_CHARS = 1800
TARGETED_SNIPPET_RADIUS = 420
_DATETIME_RE = re.compile(
    r"(?P<date>20\d{2}\s*(?:[-/.年]\s*)\d{1,2}\s*(?:[-/.月]\s*)\d{1,2}\s*日?)"
    r"\s*(?P<time>\d{1,2}\s*(?:[:：时])\s*\d{1,2}\s*分?)?"
)
_DATETIME_WITH_TIME_RE = re.compile(
    r"(?P<value>20\d{2}\s*(?:[-/.年]\s*)\d{1,2}\s*(?:[-/.月]\s*)\d{1,2}\s*日?\D{0,8}"
    r"\d{1,2}\s*(?:[:：时])\s*\d{1,2}\s*分?)"
)
_TIME_RE = re.compile(r"(?P<hour>\d{1,2})\s*(?:[:：时])\s*(?P<minute>\d{1,2})\s*分?")
_PROGRESS_TEMPLATE_HEADER_LABELS = ("患者姓名", "姓名", "科室", "床号", "住院号", "性别", "年龄")
_PROGRESS_TEMPLATE_TITLE_LINES = {"病程记录", "日常病程记录", "首次病程记录"}


def _compact(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip()


def _display_text(value: Any) -> str:
    return "\n".join(line.strip() for line in str(value or "").splitlines() if line.strip())


def _join_cn(items: list[Any]) -> str:
    values: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = _display_text(item)
        if text and text not in seen:
            values.append(text)
            seen.add(text)
    return "、".join(values)


def _brief_rule_requirement(rule: dict[str, Any]) -> str:
    text = _display_text(rule.get("check_rule") or rule.get("rule_requirement") or rule.get("rule_name") or rule.get("rule_title") or "")
    if not text:
        return "本项质控要求"
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 180:
        return text[:180].rstrip("，。；、 ") + "..."
    return text


def _fact_gap_summary(
    *,
    requirement: str,
    found_labels: list[Any],
    missing_labels: list[Any],
    target: str,
    source_label: str,
) -> str:
    found = _join_cn(found_labels) or "暂无可校验项目"
    missing = _join_cn(missing_labels) or "暂无"
    return (
        f"需复核：规则要求{requirement}。"
        f"已在{source_label}中找到：{found}。"
        f"还没有自动确认：{missing}。"
        f"因此暂时不能自动判断{target}是否完整；这表示系统还没拿到可落地证据，不等同于病历一定缺少。"
    )


def _clean_preview_text(value: Any) -> str:
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    text = re.sub(r"[#|]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _quote_around(text: str, start: int, end: int, *, radius: int = 36) -> str:
    return re.sub(r"\s+", " ", str(text or "")[max(0, start - radius): min(len(text), end + radius)]).strip()


def _parse_date_text(value: str) -> date | None:
    match = re.search(r"(20\d{2})\D+(\d{1,2})\D+(\d{1,2})", str(value or ""))
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _parse_datetime_parts(value: str, *, default_date: date | None = None) -> datetime | None:
    text = str(value or "")
    date_match = _DATETIME_RE.search(text)
    parsed_date = _parse_date_text(date_match.group("date")) if date_match else default_date
    time_match = _TIME_RE.search(text)
    if parsed_date is None or time_match is None:
        return None
    try:
        return datetime(parsed_date.year, parsed_date.month, parsed_date.day, int(time_match.group("hour")), int(time_match.group("minute")))
    except ValueError:
        return None


def _datetime_to_text(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M") if value else ""


def _extract_datetime_after_labels(text: str, labels: tuple[str, ...], *, default_date: date | None = None) -> dict[str, Any] | None:
    for label in labels:
        pattern = re.compile(
            re.escape(label)
            + r"\s*[:：]?\s*"
            + r"(?P<value>(?:20\d{2}\D+\d{1,2}\D+\d{1,2}\D*)?\s*\d{1,2}\s*(?:[:：时])\s*\d{1,2}\s*分?)"
        )
        match = pattern.search(text)
        if not match:
            continue
        parsed = _parse_datetime_parts(match.group("value"), default_date=default_date)
        if parsed is None:
            continue
        return {"value": parsed, "quote": _quote_around(text, match.start(), match.end()), "label": label}
    return None


def _extract_timed_datetimes(text: str) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    seen: set[datetime] = set()
    for match in _DATETIME_WITH_TIME_RE.finditer(str(text or "")):
        parsed = _parse_datetime_parts(match.group("value"))
        if parsed is None or parsed in seen:
            continue
        seen.add(parsed)
        values.append({"value": parsed, "quote": _quote_around(text, match.start(), match.end())})
    return values


def _extract_stay_days(text: str) -> dict[str, Any] | None:
    for pattern in (
        r"实际住院\s*(?P<value>\d{1,4})\s*天",
        r"住院天数\s*[:：]?\s*(?P<value>\d{1,4})\s*天?",
        r"住院\s*(?P<value>\d{1,4})\s*天",
    ):
        match = re.search(pattern, str(text or ""))
        if match:
            return {"value": int(match.group("value")), "quote": _quote_around(text, match.start(), match.end())}
    return None


def _extract_primary_diagnosis(text: str) -> dict[str, Any] | None:
    match = re.search(r"主要诊断\s*[:：]?\s*(?P<value>[^<\n\r。；;]{2,50})", str(text or ""))
    if not match:
        return None
    value = re.sub(r"<[^>]+>", "", match.group("value"))
    value = re.sub(r"\s+", " ", value).strip(" ：:，,")
    if not value:
        return None
    return {"value": value, "quote": _quote_around(text, match.start(), match.end())}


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


def _parsed_page_text_by_global_page(parsed_pages: list[dict[str, Any]] | None) -> dict[int, str]:
    result: dict[int, str] = {}
    for page in parsed_pages or []:
        if not isinstance(page, dict):
            continue
        try:
            page_no = int(page.get("global_page_no") or page.get("page_no") or 0)
        except (TypeError, ValueError):
            continue
        text = str(page.get("text") or "").strip()
        if page_no > 0 and text:
            result[page_no] = text
    return result


def _section_index_from_doc_id(doc_id: str) -> int | None:
    match = re.fullmatch(r"doc_(\d{4,})", str(doc_id or ""))
    if not match:
        return None
    try:
        return int(match.group(1)) - 1
    except ValueError:
        return None


def _doc_text_by_id(
    medical_record_map: dict[str, Any],
    document_sections: dict[str, Any],
    *,
    parsed_pages: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    section_text = _section_text_by_index(document_sections)
    page_text = _parsed_page_text_by_global_page(parsed_pages)
    line_index = build_ocr_line_index(parsed_pages)
    result: dict[str, str] = {}
    for doc in medical_record_map.get("documents") or []:
        if not isinstance(doc, dict):
            continue
        doc_id = str(doc.get("doc_id") or "")
        if not doc_id:
            continue
        range_parts: list[str] = []
        for source_range in doc.get("source_ranges") or []:
            if not isinstance(source_range, dict):
                continue
            range_text = text_from_ocr_range(
                line_index,
                start_page=source_range.get("start_page"),
                start_line=source_range.get("start_line"),
                end_page=source_range.get("end_page"),
                end_line=source_range.get("end_line"),
            )
            if range_text:
                range_parts.append(range_text)
        if range_parts:
            result[doc_id] = "\n".join(range_parts).strip()
            continue
        try:
            section_index = int(doc.get("source_section_index"))
        except (TypeError, ValueError):
            fallback_index = _section_index_from_doc_id(doc_id)
            section_index = fallback_index if fallback_index is not None else -1
        text_parts = [section_text.get(section_index, "")]
        display_name = str(doc.get("display_name") or doc.get("section_type") or "")
        if "病案首页" in display_name or "首页" == display_name.strip():
            for page_no in doc.get("pages") or []:
                try:
                    page_index = int(page_no)
                except (TypeError, ValueError):
                    continue
                page_value = page_text.get(page_index)
                if page_value:
                    text_parts.append(f"【病案首页原页{page_index}】\n{page_value}")
        result[doc_id] = "\n".join(part for part in text_parts if part)
    # 0603 的病历地图仍可能漏掉被错误合并在长 section 里的同意书。
    # 这些原始 section 只作为 quote 落地兜底，不进入文书 inventory。
    for section_index, text in section_text.items():
        if not text:
            continue
        source_doc_id = f"source_section_{section_index:04d}"
        result.setdefault(source_doc_id, text)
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

    map_started = time.monotonic()
    llm_map_warnings: list[dict[str, Any]] = []
    try:
        parsed_pages = state.get("parsed_pages") if isinstance(state.get("parsed_pages"), list) else []
        if parsed_pages:
            medical_record_map, warnings, stats = build_medical_record_map_with_llm(
                case_id=case_id,
                case_version=case_version,
                run_id=run_id,
                section_schema_hash=schema_hash,
                section_schema=section_schema,
                parsed_pages=parsed_pages,
            )
            state["chart_qc_0603_map_generation_stats"] = stats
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
        llm_map_warnings.append({"code": "llm_map_no_parsed_pages", "message": "未取得 OCR 分页文本，回退规则切分地图。"})
    except Exception as exc:  # noqa: BLE001
        llm_map_warnings.append(
            {
                "code": "llm_map_builder_failed",
                "message": f"LLM-first 病历地图生成失败，已回退规则切分地图：{type(exc).__name__}: {str(exc)[:240]}",
            }
        )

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
                warnings=[*llm_map_warnings, {"code": "missing_document_sections", "message": message}],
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
            "source": "failed",
            "documents": [],
            "document_inventory": [],
            "warnings": [*llm_map_warnings, {"code": "missing_document_sections", "message": message}],
        }
        return state

    medical_record_map, warnings = build_medical_record_map_from_sections(
        case_id=case_id,
        case_version=case_version,
        run_id=run_id,
        section_schema_hash=schema_hash,
        section_schema=section_schema,
        document_sections=bundle,
        source="fallback_rule",
    )
    warnings = [*llm_map_warnings, *warnings]
    medical_record_map["source"] = "fallback_rule"
    medical_record_map["generation_stats"] = {
        "source": "fallback_rule",
        "elapsed_ms": int((time.monotonic() - map_started) * 1000),
        "llm_attempted": bool(llm_map_warnings),
        "fallback_reason": llm_map_warnings[0]["code"] if llm_map_warnings else "llm_map_not_used",
    }
    state["chart_qc_0603_map_generation_stats"] = medical_record_map["generation_stats"]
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


def _snippet_keywords_for_rules(rules: list[dict[str, Any]] | None) -> list[str]:
    text = _rule_text_for_selection(rules)
    keywords: list[str] = []

    def add(*items: str) -> None:
        for item in items:
            if item and item not in keywords:
                keywords.append(item)

    if any(token in text for token in ("出院医嘱", "出院指导", "随诊", "随访", "复诊", "复查")):
        add("出院医嘱", "出院指导", "不适随诊", "随诊", "随访", "复诊", "复查")
    if "鉴别诊断" in text or ("鉴别" in text and "诊断" in text):
        add("鉴别诊断", "无需鉴别", "无须鉴别")
    if any(token in text for token in ("漏诊", "误诊", "诊断")):
        add("入院诊断", "初步诊断", "主要诊断", "出院诊断", "诊断依据", "鉴别诊断")
    return keywords


def _keyword_pattern(keyword: str) -> re.Pattern[str] | None:
    compact = _compact(keyword)
    if len(compact) < 2:
        return None
    return re.compile(r"\s*".join(re.escape(char) for char in compact))


def _targeted_snippets(text: str, keywords: list[str]) -> list[str]:
    if not text or not keywords:
        return []
    snippets: list[str] = []
    seen: set[str] = set()
    for keyword in keywords:
        pattern = _keyword_pattern(keyword)
        if pattern is None:
            continue
        for match in pattern.finditer(text):
            start = max(0, match.start() - TARGETED_SNIPPET_RADIUS)
            end = min(len(text), match.end() + TARGETED_SNIPPET_RADIUS)
            snippet = _clean_preview_text(text[start:end])
            compact = _compact(snippet)
            if not compact or compact in seen:
                continue
            seen.add(compact)
            snippets.append(snippet)
            if len(" ".join(snippets)) >= MAX_TARGETED_SNIPPET_CHARS:
                return snippets
            break
    return snippets


def _preview_with_targeted_snippets(text: str, keywords: list[str]) -> str:
    cleaned = _clean_preview_text(text)
    if not cleaned:
        return ""
    preview = cleaned
    truncated = False
    if len(preview) > MAX_DOC_PREVIEW_CHARS:
        preview = preview[:MAX_DOC_PREVIEW_CHARS].rstrip() + "..."
        truncated = True
    snippets = [
        snippet
        for snippet in _targeted_snippets(text, keywords)
        if _compact(snippet) and _compact(snippet) not in _compact(preview)
    ]
    if not snippets:
        return preview
    snippet_block = " 【相关证据片段，仅用于召回】 " + " / ".join(snippets)
    if not truncated and len(preview) + len(snippet_block) <= MAX_DOC_PREVIEW_CHARS:
        return preview + snippet_block
    keep = max(800, MAX_DOC_PREVIEW_CHARS - len(snippet_block) - 4)
    return preview[:keep].rstrip() + "..." + snippet_block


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


def _document_label_rank(doc: dict[str, Any], desired_labels: list[str]) -> int:
    for index, label in enumerate(desired_labels):
        if _document_matches_label(doc, label):
            return index
    return len(desired_labels)


def _document_context(
    medical_record_map: dict[str, Any],
    *,
    doc_text: dict[str, str] | None = None,
    rules: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    desired_labels = _desired_document_labels(rules)
    snippet_keywords = _snippet_keywords_for_rules(rules)
    source_docs = [doc for doc in medical_record_map.get("documents") or [] if isinstance(doc, dict)]
    if desired_labels:
        selected_with_index = [
            (index, doc)
            for index, doc in enumerate(source_docs)
            if any(_document_matches_label(doc, label) for label in desired_labels)
        ]
        selected = [
            doc
            for _index, doc in sorted(
                selected_with_index,
                key=lambda item: (_document_label_rank(item[1], desired_labels), item[0]),
            )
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
        preview = _preview_with_targeted_snippets(preview, snippet_keywords)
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


def _docs_matching_label(medical_record_map: dict[str, Any], label: str) -> list[dict[str, Any]]:
    return [
        doc
        for doc in medical_record_map.get("documents") or []
        if isinstance(doc, dict) and _document_matches_label(doc, label)
    ]


def _combined_doc_text(
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
    labels: list[str],
) -> str:
    doc_ids: list[str] = []
    for label in labels:
        for doc in _docs_matching_label(medical_record_map, label):
            doc_id = str(doc.get("doc_id") or "")
            if doc_id and doc_id not in doc_ids:
                doc_ids.append(doc_id)
    return "\n".join(doc_text.get(doc_id, "") for doc_id in doc_ids if doc_text.get(doc_id)).strip()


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
        "source": medical_record_map.get("source"),
        "counts": medical_record_map.get("counts") or {},
        "possible_case_features": medical_record_map.get("possible_case_features") or {},
        "case_features": medical_record_map.get("case_features") or {},
        "document_inventory": medical_record_map.get("document_inventory") or [],
        "qc_ready_facts": [
            {
                "fact_key": fact.get("fact_key"),
                "label": fact.get("label"),
                "value": fact.get("value"),
                "value_text": fact.get("value_text"),
                "doc_id": fact.get("doc_id"),
                "evidence_quote": fact.get("evidence_quote"),
                "validation_status": fact.get("validation_status"),
            }
            for fact in medical_record_map.get("qc_ready_facts") or []
            if isinstance(fact, dict)
        ][:40],
        "timeline": [
            {
                "event_key": item.get("event_key"),
                "label": item.get("label"),
                "time_text": item.get("time_text"),
                "doc_id": item.get("doc_id"),
                "evidence_quote": item.get("evidence_quote"),
                "validation_status": item.get("validation_status"),
            }
            for item in medical_record_map.get("timeline") or []
            if isinstance(item, dict)
        ][:40],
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
    compact_text = _compact(text)
    if compact_quote in compact_text:
        return True
    if len(compact_quote) < 12 or not compact_text:
        return False
    probe = compact_quote[:240]
    window_size = min(len(compact_text), max(len(probe) + 40, int(len(probe) * 1.35)))
    step = max(8, len(probe) // 4)
    for start in range(0, max(1, len(compact_text) - window_size + 1), step):
        window = compact_text[start:start + window_size]
        if SequenceMatcher(None, probe, window).ratio() >= 0.86:
            return True
    return False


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


def _result_for_rule(
    rule: dict[str, Any],
    *,
    status: str,
    summary: str,
    reasoning: str,
    source: str,
    problem_items: list[dict[str, Any]] | None = None,
    evidence_refs: list[dict[str, Any]] | None = None,
    confidence: float | None = None,
) -> dict[str, Any]:
    code = _rule_code(rule)
    return {
        "code": code,
        "rule_code": code,
        "rule_title": str(rule.get("rule_title") or rule.get("source_name") or ""),
        "rule_requirement": str(rule.get("check_rule") or rule.get("rule_requirement") or rule.get("rule_name") or ""),
        "status": status,
        "summary": summary,
        "reasoning": reasoning,
        "problem_items": list(problem_items or []),
        "evidence_refs": list(evidence_refs or []),
        "confidence": confidence,
        "source": source,
    }


def _fact_truthy(fact: dict[str, Any]) -> bool:
    value = fact.get("value")
    if isinstance(value, bool):
        return value
    text = _compact(fact.get("value_text") or value)
    if not text:
        return False
    return text.lower() in {"true", "yes", "present", "pass", "符合"} or any(token in text for token in ("存在", "已见", "已记录", "符合", "有"))


def _facts_by_key(medical_record_map: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {}
    for group in ("qc_ready_facts", "extracted_facts", "timeline"):
        for fact in medical_record_map.get(group) or []:
            if not isinstance(fact, dict):
                continue
            key = str(fact.get("fact_key") or fact.get("event_key") or "").strip()
            if not key:
                continue
            result.setdefault(key, []).append(fact)
    return result


def _fact_evidence_ref(fact: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    quote = str(fact.get("evidence_quote") or "").strip()
    if not quote:
        return None
    doc_id = str(fact.get("doc_id") or "").strip()
    if doc_id and doc_id in doc_text:
        return {"source_kind": "document_quote", "doc_id": doc_id, "quote": quote, "page": fact.get("page")}
    return None


def _validated_fact_refs(
    facts: list[dict[str, Any]],
    *,
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
) -> list[dict[str, Any]]:
    refs = [
        ref
        for fact in facts
        if isinstance(fact, dict) and str(fact.get("validation_status") or "") == "validated"
        for ref in [_fact_evidence_ref(fact, doc_text)]
        if ref
    ]
    landed, validated, _errors = _validate_evidence_refs(refs, medical_record_map=medical_record_map, doc_text=doc_text)
    return validated if landed else []


def _primary_diagnosis_terms_from_text(text: str) -> list[str]:
    terms: list[str] = []
    for pattern in (
        r"(?P<value>[\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9（）()、，,]{1,40})\s*主要诊断",
        r"主要诊断\s*[:：]?\s*(?P<value>[\u4e00-\u9fff][^\n\r。；;]{1,50})",
    ):
        for match in re.finditer(pattern, str(text or "")):
            value = re.sub(r"<[^>]+>", "", match.group("value"))
            value = re.split(r"(?:其他诊断|入院诊断|出院诊断|门诊诊断|损伤|中毒|病理诊断)", value)[0]
            value = re.sub(r"\b[A-Z]\d{1,3}(?:\.\w+)?\b", "", value)
            value = re.sub(r"\s+", "", value).strip(" ：:，,、.。；;0123456789")
            if len(re.findall(r"[\u4e00-\u9fff]", value)) >= 2 and value not in terms:
                terms.append(value)
    return terms


def _validated_text_ref_for_doc(doc_id: str, text: str, token: str, *, medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    if not doc_id or not token:
        return None
    idx = str(text or "").find(token)
    if idx >= 0:
        quote = _quote_around(text, idx, idx + len(token), radius=70)
    else:
        quote = ""
        compact_token = _compact(token)
        for line in str(text or "").splitlines():
            if compact_token and compact_token in _compact(line):
                quote = line.strip()
                break
    if not quote:
        return None
    landed, refs, _errors = _validate_evidence_refs(
        [{"source_kind": "document_quote", "doc_id": doc_id, "quote": quote}],
        medical_record_map=medical_record_map,
        doc_text=doc_text,
    )
    return refs[0] if landed and refs else None


def _diagnosis_consistency_for_death_case(
    rule: dict[str, Any],
    *,
    primary_fact: dict[str, Any] | None,
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
) -> dict[str, Any] | None:
    if not primary_fact:
        return None
    death_docs = [
        doc
        for label in ("死亡记录", "死亡病例讨论记录")
        for doc in _docs_matching_label(medical_record_map, label)
    ]
    if not death_docs:
        return None
    primary_sources = [
        str(primary_fact.get("evidence_quote") or ""),
        str(primary_fact.get("value_text") or ""),
        str(primary_fact.get("value") or ""),
        _combined_doc_text(medical_record_map, doc_text, ["病案首页"]),
    ]
    primary_terms: list[str] = []
    for source in primary_sources:
        for term in _primary_diagnosis_terms_from_text(source):
            if term not in primary_terms:
                primary_terms.append(term)
    if not primary_terms:
        return None
    primary_refs = _validated_fact_refs([primary_fact], medical_record_map=medical_record_map, doc_text=doc_text)
    for doc in death_docs:
        doc_id = str(doc.get("doc_id") or "")
        text = doc_text.get(doc_id, "")
        compact_text = _compact(text)
        if not compact_text:
            continue
        for term in primary_terms:
            if _compact(term) not in compact_text:
                continue
            death_ref = _validated_text_ref_for_doc(
                doc_id,
                text,
                term,
                medical_record_map=medical_record_map,
                doc_text=doc_text,
            )
            refs = [*primary_refs, *([death_ref] if death_ref else [])]
            if len(refs) >= 2:
                return _result_for_rule(
                    rule,
                    status="pass",
                    summary=f"符合：本例为死亡病例，病案首页主要诊断“{term}”可在死亡记录/死亡病例讨论诊断中找到。",
                    reasoning="3.3.2 在死亡病例中不强求普通出院记录作为对照；0603 使用病案首页主要诊断与死亡记录/死亡病例讨论中的死亡诊断进行一致性核对。",
                    source="deterministic_0603_death_diagnosis_consistency",
                    evidence_refs=refs,
                    confidence=0.84,
                )
    death_refs: list[dict[str, Any]] = []
    for doc in death_docs:
        doc_id = str(doc.get("doc_id") or "")
        text = doc_text.get(doc_id, "")
        for token in ("死亡诊断", "死亡原因", "讨论意见"):
            ref = _validated_text_ref_for_doc(doc_id, text, token, medical_record_map=medical_record_map, doc_text=doc_text)
            if ref:
                death_refs.append(ref)
                break
    refs = [*primary_refs, *death_refs[:1]]
    return _result_for_rule(
        rule,
        status="review_needed",
        summary="需复核：已找到病案首页主要诊断，也找到了死亡记录/死亡病例讨论，但还没有自动确认可直接比对的死亡诊断文本。",
        reasoning="死亡病例可用死亡记录或死亡病例讨论作为诊断一致性的对照；但只有两边诊断原文能明确匹配时，系统才自动判为符合。",
        source="llm_map_fact_gap",
        evidence_refs=refs,
        confidence=0.2,
    )


_OCR_SIGNATURE_PASS_CODES = {"2.7.2", "3.1.4", "3.4.1", "3.4.2"}
_OCR_SIGNATURE_DOC_LABELS = (
    "授权委托书",
    "知情同意书",
    "入院记录",
    "出院记录",
    "病程记录",
    "会诊记录",
    "手术记录",
)
_OCR_SIGNATURE_TOKENS = (
    "患者签名",
    "患者签字",
    "家属签名",
    "家属签字",
    "医师签名",
    "医师签字",
    "签名",
    "签字",
    "授权人",
    "被授权人",
    "委托人",
)
_OCR_NAME_TOKENS = ("患者姓名", "姓名")

_ADMISSION_REQUIRED_TEXT_FIELDS: list[tuple[str, str, tuple[str, ...]]] = [
    ("admission_record_general_info_present", "一般项目", ("患者姓名", "性别", "年龄", "民族", "婚姻", "入院时间", "记录时间", "病史陈述者")),
    ("admission_record_chief_complaint_present", "主诉", ("主诉",)),
    ("admission_record_present_illness_present", "现病史", ("现病史",)),
    ("admission_record_past_history_present", "既往史", ("既往史",)),
    ("admission_record_personal_history_present", "个人史", ("个人史",)),
    ("admission_record_marriage_history_present", "婚姻史", ("婚姻史", "婚育史", "月经及婚姻史")),
    ("admission_record_menstrual_reproductive_history_present", "月经生育史", ("月经", "生育史", "月经及婚姻史")),
    ("admission_record_family_history_present", "家族史", ("家族史",)),
    ("admission_record_physical_exam_present", "体格检查", ("体格检查",)),
    ("admission_record_specialty_exam_present", "专科情况", ("专科情况", "专科检查")),
    ("admission_record_auxiliary_exam_present", "辅助检查", ("辅助检查",)),
    ("admission_record_initial_diagnosis_present", "初步诊断", ("初步诊断",)),
    ("admission_record_doctor_signature_present", "医师签名", ("医师签名", "记录医师", "签名")),
]

_PHYSICAL_EXAM_TEXT_FIELDS: list[tuple[str, str, tuple[str, ...]]] = [
    ("admission_physical_vitals_present", "体温/脉搏/呼吸/血压", ("T", "P", "R", "BP")),
    ("admission_physical_general_condition_present", "一般情况", ("发育", "营养", "意识", "精神", "一般情况")),
    ("admission_physical_skin_mucosa_present", "皮肤黏膜", ("皮肤", "黏膜", "粘膜")),
    ("admission_physical_lymph_nodes_present", "全身浅表淋巴结", ("浅表淋巴结", "淋巴结")),
    ("admission_physical_head_organs_present", "头部及器官", ("头颅", "眼", "耳", "鼻", "口", "咽")),
    ("admission_physical_neck_present", "颈部", ("颈部", "颈软", "气管", "甲状腺")),
    ("admission_physical_chest_present", "胸部", ("胸廓", "双肺", "心前区", "心率", "瓣膜", "心脏")),
    ("admission_physical_abdomen_present", "腹部", ("腹部", "肝", "脾", "Murphy", "肠鸣音")),
    ("admission_physical_rectum_anus_present", "直肠肛门", ("直肠", "肛门")),
    ("admission_physical_external_genitalia_present", "外生殖器", ("外生殖器",)),
    ("admission_physical_spine_present", "脊柱", ("脊柱",)),
    ("admission_physical_limbs_present", "四肢", ("四肢", "双下肢")),
    ("admission_physical_neurology_present", "神经系统", ("肌力", "反射", "巴彬斯基", "脑膜刺激征", "神经系统")),
]

_SPECIAL_DRUG_TOKENS = (
    "万古霉素",
    "亚胺培南",
    "美罗培南",
    "替加环素",
    "利奈唑胺",
    "伏立康唑",
    "特殊使用级",
    "抗肿瘤",
    "化疗医嘱",
    "化疗药物",
    "靶向",
    "免疫制剂",
    "大剂量激素",
)


def _ocr_signature_or_identity_pass_result(
    rule: dict[str, Any],
    *,
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
) -> dict[str, Any] | None:
    code = _rule_code(rule)
    rule_text = " ".join(
        str(rule.get(key) or "")
        for key in ("rule_title", "source_name", "check_rule", "rule_requirement", "rule_name")
    )
    if code not in _OCR_SIGNATURE_PASS_CODES:
        return None
    tokens = _OCR_SIGNATURE_TOKENS + (_OCR_NAME_TOKENS if code == "2.7.2" or "姓名" in rule_text else ())
    selected_doc_ids: list[str] = []
    for label in _OCR_SIGNATURE_DOC_LABELS:
        for doc in _docs_matching_label(medical_record_map, label):
            doc_id = str(doc.get("doc_id") or "")
            if doc_id and doc_id in doc_text and doc_id not in selected_doc_ids:
                selected_doc_ids.append(doc_id)
    if not selected_doc_ids:
        selected_doc_ids = list(doc_text.keys())

    refs: list[dict[str, Any]] = []
    for doc_id in selected_doc_ids:
        text = doc_text.get(doc_id, "")
        for token in tokens:
            idx = text.find(token)
            if idx < 0:
                continue
            refs.append(
                {
                    "source_kind": "document_quote",
                    "doc_id": doc_id,
                    "quote": _quote_around(text, idx, idx + len(token), radius=54),
                }
            )
            break
        if len(refs) >= 4:
            break
    landed, validated_refs, _errors = _validate_evidence_refs(refs, medical_record_map=medical_record_map, doc_text=doc_text)
    if not landed:
        return None
    return _result_for_rule(
        rule,
        status="pass",
        summary="符合：按当前0603签字/授权/姓名一致性质控口径，OCR 已识别到签字、签名、授权或姓名线索。",
        reasoning="用户指定：涉及签字、授权一致性、姓名一致性等规则时，只要 OCR 已识别出相关签字/身份线索，即按符合处理；本项证据片段已由后端在原文中校验通过。",
        source="deterministic_0603_ocr_signature_pass",
        evidence_refs=validated_refs,
        confidence=0.82,
    )


def _resolve_0603_fact_layer_rule(
    rule: dict[str, Any],
    *,
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
) -> dict[str, Any] | None:
    code = _rule_code(rule)
    facts = _facts_by_key(medical_record_map)

    def first_truthy(key: str) -> dict[str, Any] | None:
        for fact in facts.get(key) or []:
            if str(fact.get("validation_status") or "") == "validated" and _fact_truthy(fact):
                return fact
        return None

    def first_validated(key: str) -> dict[str, Any] | None:
        for fact in facts.get(key) or []:
            if str(fact.get("validation_status") or "") == "validated":
                return fact
        return None

    def validated_facts(key: str) -> list[dict[str, Any]]:
        return [
            fact
            for fact in facts.get(key) or []
            if str(fact.get("validation_status") or "") == "validated"
        ]

    def fact_datetime(fact: dict[str, Any] | None) -> datetime | None:
        if not fact:
            return None
        for key in ("time_text", "value_text", "value", "evidence_quote"):
            parsed = _parse_datetime_parts(str(fact.get(key) or ""))
            if parsed:
                return parsed
        return None

    def earliest_validated_datetime_fact(
        key: str,
        *,
        not_before: datetime | None = None,
    ) -> tuple[dict[str, Any] | None, datetime | None]:
        selected_fact: dict[str, Any] | None = None
        selected_at: datetime | None = None
        for fact in validated_facts(key):
            parsed = fact_datetime(fact)
            if not parsed:
                continue
            if not_before and parsed < not_before:
                continue
            if selected_at is None or parsed < selected_at:
                selected_fact = fact
                selected_at = parsed
        return selected_fact, selected_at

    def validated_datetime_facts(key: str) -> list[tuple[dict[str, Any], datetime]]:
        items: list[tuple[dict[str, Any], datetime]] = []
        for fact in validated_facts(key):
            parsed = fact_datetime(fact)
            if parsed:
                items.append((fact, parsed))
        return sorted(items, key=lambda item: item[1])

    def inventory_status(label: str) -> str | None:
        item = _inventory_item(medical_record_map, label)
        if not item:
            return None
        return str(item.get("status") or item.get("state") or "").strip().lower() or None

    def field_fact_from_text(fact_key: str, label: str, patterns: tuple[str, ...], preferred_labels: tuple[str, ...]) -> dict[str, Any] | None:
        ref = _validated_pattern_ref(
            medical_record_map=medical_record_map,
            doc_text=doc_text,
            patterns=patterns,
            preferred_labels=preferred_labels,
        )
        return _fact_from_validated_ref(fact_key=fact_key, label=label, ref=ref)

    def first_validated_or_text(fact_key: str, label: str, patterns: tuple[str, ...], preferred_labels: tuple[str, ...]) -> dict[str, Any] | None:
        return first_validated(fact_key) or field_fact_from_text(fact_key, label, patterns, preferred_labels)

    signature_pass = _ocr_signature_or_identity_pass_result(rule, medical_record_map=medical_record_map, doc_text=doc_text)
    if signature_pass:
        return signature_pass

    if code == "1.1.1":
        required_fields = _ADMISSION_REQUIRED_TEXT_FIELDS
        selected = [
            (label, first_validated_or_text(key, label, patterns, ("入院记录",)))
            for key, label, patterns in required_fields
        ]
        present = [fact for _label, fact in selected if fact]
        refs = _validated_fact_refs(present, medical_record_map=medical_record_map, doc_text=doc_text)
        if len(present) == len(required_fields) and len(refs) >= 6:
            return _result_for_rule(
                rule,
                status="pass",
                summary=f"符合：入院记录已自动确认包含规则要求的主要项目，包括：{_join_cn([label for _key, label, _patterns in required_fields])}。",
                reasoning="这些项目都有可落地的原文证据，系统可以直接判断入院记录完整。",
                source="llm_map_fact_verified",
                evidence_refs=refs,
                confidence=0.84,
            )
        if refs:
            missing_labels = [label for label, fact in selected if fact is None]
            found_labels = [label for label, fact in selected if fact]
            return _result_for_rule(
                rule,
                status="review_needed",
                summary=_fact_gap_summary(
                    requirement="入院记录包含一般项目、主诉、现病史、既往史、个人史、婚姻史、月经生育史、家族史、体格检查、专科情况、辅助检查、初步诊断和医师签名",
                    found_labels=found_labels,
                    missing_labels=missing_labels,
                    target="入院记录",
                    source_label="入院记录",
                ),
                reasoning="只有规则要求的所有项目都有可落地原文证据时，系统才自动判为符合；当前缺少上述项目的可校验证据，所以需要人工复核。",
                source="llm_map_fact_gap",
                evidence_refs=refs,
                confidence=0.2,
            )
    if code == "1.1.2":
        physical_fields = _PHYSICAL_EXAM_TEXT_FIELDS
        selected = [
            (label, first_validated_or_text(key, label, patterns, ("入院记录",)))
            for key, label, patterns in physical_fields
        ]
        present = [fact for _label, fact in selected if fact]
        refs = _validated_fact_refs(present, medical_record_map=medical_record_map, doc_text=doc_text)
        if len(present) == len(physical_fields) and len(refs) >= 6:
            return _result_for_rule(
                rule,
                status="pass",
                summary=f"符合：体格检查已自动确认覆盖规则要求的主要项目，包括：{_join_cn([label for _key, label, _patterns in physical_fields])}。",
                reasoning="这些体格检查项目都有可落地的原文证据，系统可以直接判断查体完整规范。",
                source="llm_map_fact_verified",
                evidence_refs=refs,
                confidence=0.84,
            )
        if refs:
            missing_labels = [label for label, fact in selected if fact is None]
            found_labels = [label for label, fact in selected if fact]
            return _result_for_rule(
                rule,
                status="review_needed",
                summary=_fact_gap_summary(
                    requirement="体格检查覆盖生命体征、一般情况、皮肤黏膜、全身浅表淋巴结、头颈胸腹、肛门外生殖器、脊柱四肢和神经系统等项目",
                    found_labels=found_labels,
                    missing_labels=missing_labels,
                    target="体格检查",
                    source_label="体格检查",
                ),
                reasoning="只有规则要求的查体项目都有可落地原文证据时，系统才自动判为符合；当前缺少上述项目的可校验证据，所以需要人工复核。",
                source="llm_map_fact_gap",
                evidence_refs=refs,
                confidence=0.2,
            )
    if code == "1.2.3":
        fact = first_truthy("discharge_followup_instruction_present")
        refs = _validated_fact_refs([fact] if fact else [], medical_record_map=medical_record_map, doc_text=doc_text)
        if refs:
            return _result_for_rule(
                rule,
                status="pass",
                summary="符合：出院医嘱中已找到复诊、复查或随诊类告知。",
                reasoning="该告知内容有可落地的原文证据，系统可以直接判断本项符合。",
                source="llm_map_fact_verified",
                evidence_refs=refs,
                confidence=0.86,
            )
    if code == "1.3.3":
        fact = first_truthy("first_progress_differential_diagnosis_present")
        refs = _validated_fact_refs([fact] if fact else [], medical_record_map=medical_record_map, doc_text=doc_text)
        if refs:
            return _result_for_rule(
                rule,
                status="pass",
                summary="符合：首次病程记录中已找到鉴别诊断相关内容。",
                reasoning="鉴别诊断内容有可落地的原文证据，系统可以直接判断本项符合。",
                source="llm_map_fact_verified",
                evidence_refs=refs,
                confidence=0.86,
            )
    if code == "1.10.2":
        requests = validated_datetime_facts("consultation_request_time")
        arrivals = validated_datetime_facts("consultation_arrival_time") or validated_datetime_facts("consultation_opinion_time")
        pairs: list[tuple[dict[str, Any], dict[str, Any], datetime, datetime, float]] = []
        used_arrival_ids: set[int] = set()
        for request_fact, request_at in requests:
            same_page = [
                (idx, fact, at)
                for idx, (fact, at) in enumerate(arrivals)
                if idx not in used_arrival_ids
                and fact.get("page") == request_fact.get("page")
                and at >= request_at
            ]
            candidates = same_page or [
                (idx, fact, at)
                for idx, (fact, at) in enumerate(arrivals)
                if idx not in used_arrival_ids and at >= request_at
            ]
            if not candidates:
                continue
            idx, arrival_fact, arrival_at = min(candidates, key=lambda item: item[2] - request_at)
            used_arrival_ids.add(idx)
            pairs.append((request_fact, arrival_fact, request_at, arrival_at, (arrival_at - request_at).total_seconds() / 60.0))
        if pairs and len(pairs) == len(requests):
            refs = _validated_fact_refs(
                [fact for pair in pairs for fact in (pair[0], pair[1])],
                medical_record_map=medical_record_map,
                doc_text=doc_text,
            )
            if len(refs) >= 2:
                def limit_minutes(pair: tuple[dict[str, Any], dict[str, Any], datetime, datetime, float]) -> int:
                    quote_text = _compact(" ".join(str(fact.get("evidence_quote") or "") for fact in (pair[0], pair[1])))
                    return 10 if "急会诊" in quote_text or "急诊会诊" in quote_text else 24 * 60

                over_limit = [pair for pair in pairs if pair[4] < 0 or pair[4] > limit_minutes(pair)]
                if over_limit:
                    worst = max(over_limit, key=lambda pair: pair[4] - limit_minutes(pair))
                    threshold = limit_minutes(worst)
                    threshold_label = "10分钟" if threshold == 10 else "24小时"
                    return _result_for_rule(
                        rule,
                        status="issue",
                        summary=f"不符合：已找到会诊申请时间和到达/意见时间，间隔约 {worst[4]:.0f} 分钟，超过{threshold_label}要求。",
                        reasoning="系统用原文中可校验的会诊时间计算时限；急会诊按10分钟，普通会诊按24小时。",
                        source="llm_map_fact_verified",
                        problem_items=[{"label": "会诊完成超时", "detail": f"申请 {_datetime_to_text(worst[2])}，到达/意见 {_datetime_to_text(worst[3])}"}],
                        evidence_refs=refs,
                        confidence=0.86,
                    )
                max_minutes = max(pair[4] for pair in pairs)
                return _result_for_rule(
                    rule,
                    status="pass",
                    summary=f"符合：已找到 {len(pairs)} 次会诊申请时间和到达/意见时间，最大间隔约 {max_minutes:.0f} 分钟，未超过对应时限要求。",
                    reasoning="系统用原文中可校验的会诊时间计算时限；急会诊按10分钟，普通会诊按24小时。",
                    source="llm_map_fact_verified",
                    evidence_refs=refs,
                    confidence=0.86,
                )
    if code == "2.2.3":
        fact = first_truthy("first_superior_round_with_plan_within_48h")
        refs = _validated_fact_refs([fact] if fact else [], medical_record_map=medical_record_map, doc_text=doc_text)
        if refs:
            return _result_for_rule(
                rule,
                status="pass",
                summary="符合：首次上级医师查房在规定时间内完成，并已找到诊疗计划或嘱托。",
                reasoning="查房时间和计划内容都有可落地的原文证据，系统可以直接判断本项符合。",
                source="llm_map_fact_verified",
                evidence_refs=refs,
                confidence=0.84,
            )
        admission_fact = first_validated("admission_time") or first_validated("cover_sheet_admission_time")
        plan_fact = first_truthy("first_superior_round_has_plan")
        admission_at = fact_datetime(admission_fact)
        round_fact, round_at = earliest_validated_datetime_fact(
            "first_superior_round_time",
            not_before=admission_at,
        )
        refs = _validated_fact_refs(
            [fact for fact in (admission_fact, round_fact, plan_fact) if fact],
            medical_record_map=medical_record_map,
            doc_text=doc_text,
        )
        if admission_at and round_at and plan_fact and len(refs) >= 2:
            delta_hours = (round_at - admission_at).total_seconds() / 3600.0
            if 0 <= delta_hours <= 48:
                return _result_for_rule(
                    rule,
                    status="pass",
                    summary=f"符合：已找到入院时间和首次上级医师查房时间，查房距入院约 {delta_hours:.1f} 小时，并包含诊疗计划或嘱托。",
                    reasoning="系统用原文中可校验的入院时间、查房时间和计划内容判断本项符合。",
                    source="llm_map_fact_verified",
                    evidence_refs=refs,
                    confidence=0.84,
                )
    if code == "2.6.1":
        death_fact, death_at = earliest_validated_datetime_fact("death_time")
        discussion_fact, discussion_at = earliest_validated_datetime_fact("death_discussion_time", not_before=death_at)
        refs = _validated_fact_refs(
            [fact for fact in (death_fact, discussion_fact) if fact],
            medical_record_map=medical_record_map,
            doc_text=doc_text,
        )
        if death_at and discussion_at and len(refs) >= 2:
            delta_days = (discussion_at.date() - death_at.date()).days
            if 0 <= delta_days <= 7:
                return _result_for_rule(
                    rule,
                    status="pass",
                    summary=f"符合：已找到死亡时间和死亡病例讨论时间，讨论在死亡后 {delta_days} 天内完成。",
                    reasoning="系统用原文中可校验的死亡时间和讨论时间计算日期差，结果在1周要求内。",
                    source="llm_map_fact_verified",
                    evidence_refs=refs,
                    confidence=0.86,
                )
            return _result_for_rule(
                rule,
                status="issue",
                summary=f"不符合：已找到死亡时间和死亡病例讨论时间，讨论距死亡 {delta_days} 天，超过1周要求。",
                reasoning="系统用原文中可校验的死亡时间和讨论时间计算日期差，结果超过规则时限。",
                source="llm_map_fact_verified",
                problem_items=[{"label": "死亡病例讨论超时", "detail": f"死亡 {_datetime_to_text(death_at)}，讨论 {_datetime_to_text(discussion_at)}"}],
                evidence_refs=refs,
                confidence=0.86,
            )
    if code == "3.3.1":
        cover_text = _combined_doc_text(medical_record_map, doc_text, ["病案首页"])
        cover_doc = (_docs_matching_label(medical_record_map, "病案首页") or [{}])[0]
        cover_doc_id = str(cover_doc.get("doc_id") or "")

        def cover_fact_from_text(key: str, label: str, extracted: dict[str, Any] | None) -> dict[str, Any] | None:
            if not extracted or not cover_doc_id:
                return None
            quote = str(extracted.get("quote") or "")
            if not quote:
                return None
            landed, refs, _errors = _validate_evidence_refs(
                [{"source_kind": "document_quote", "doc_id": cover_doc_id, "quote": quote}],
                medical_record_map=medical_record_map,
                doc_text=doc_text,
            )
            if not landed or not refs:
                return None
            value = extracted.get("value")
            if isinstance(value, datetime):
                value_text = _datetime_to_text(value)
            else:
                value_text = str(value)
            return {
                "fact_key": key,
                "label": label,
                "value": value,
                "value_text": value_text,
                "doc_id": cover_doc_id,
                "evidence_quote": refs[0].get("quote"),
                "validation_status": "validated",
            }

        extracted_cover = {
            "cover_sheet_admission_time": cover_fact_from_text("cover_sheet_admission_time", "病案首页入院时间", _extract_datetime_after_labels(cover_text, ("入院时间", "入院日期", "入院"))),
            "cover_sheet_discharge_time": cover_fact_from_text("cover_sheet_discharge_time", "病案首页出院时间", _extract_datetime_after_labels(cover_text, ("出院时间", "出院日期", "出院"))),
            "cover_sheet_actual_stay_days": cover_fact_from_text("cover_sheet_actual_stay_days", "病案首页实际住院天数", _extract_stay_days(cover_text)),
            "cover_sheet_primary_diagnosis": cover_fact_from_text("cover_sheet_primary_diagnosis", "病案首页主要诊断", _extract_primary_diagnosis(cover_text)),
        }
        required_keys = [
            "cover_sheet_admission_time",
            "cover_sheet_discharge_time",
            "cover_sheet_actual_stay_days",
            "cover_sheet_primary_diagnosis",
        ]
        selected = [first_validated(key) or extracted_cover.get(key) for key in required_keys]
        if all(selected):
            refs = _validated_fact_refs([fact for fact in selected if fact], medical_record_map=medical_record_map, doc_text=doc_text)
            if len(refs) >= 3:
                return _result_for_rule(
                    rule,
                    status="pass",
                    summary="符合：病案首页已自动确认包含入院时间、出院时间、住院天数和主要诊断等关键字段。",
                    reasoning="这些首页关键字段都有可落地的原文证据，系统可以直接判断首页关键字段完整。",
                    source="llm_map_fact_verified",
                    evidence_refs=refs,
                    confidence=0.86,
                )
        present_facts = [fact for fact in selected if fact]
        if present_facts:
            labels = ("入院时间", "出院时间", "住院天数", "主要诊断")
            missing_labels = [label for label, fact in zip(labels, selected) if fact is None]
            found_labels = [label for label, fact in zip(labels, selected) if fact]
            refs = _validated_fact_refs(present_facts, medical_record_map=medical_record_map, doc_text=doc_text)
            if refs:
                return _result_for_rule(
                    rule,
                    status="review_needed",
                    summary=_fact_gap_summary(
                        requirement="病案首页填写完整、准确，至少能确认入院时间、出院时间、住院天数和主要诊断等关键字段",
                        found_labels=found_labels,
                        missing_labels=missing_labels,
                        target="病案首页关键字段",
                        source_label="病案首页",
                    ),
                    reasoning="只有首页关键字段都有可落地原文证据时，系统才自动判为符合；当前缺少上述字段的可校验证据，所以需要人工复核。",
                    source="llm_map_fact_gap",
                    evidence_refs=refs,
                    confidence=0.2,
                )
    if code == "3.3.2":
        primary_fact = first_validated("cover_sheet_primary_diagnosis")
        death_case_result = _diagnosis_consistency_for_death_case(
            rule,
            primary_fact=primary_fact,
            medical_record_map=medical_record_map,
            doc_text=doc_text,
        )
        if death_case_result:
            return death_case_result
        discharge_status = inventory_status("出院记录") or inventory_status("死亡记录")
        refs = _validated_fact_refs([primary_fact] if primary_fact else [], medical_record_map=medical_record_map, doc_text=doc_text)
        if primary_fact and discharge_status in {"uncertain", "absent", "missing", "not_found"}:
            return _result_for_rule(
                rule,
                status="review_needed",
                summary="需复核：已找到病案首页主要诊断，但出院记录或死亡相关记录没有被稳定识别，暂时不能自动核对诊断是否一致。",
                reasoning="诊断一致性需要两侧都有稳定文书和可落地原文证据；当前缺少稳定的对照文书，所以需要人工复核。",
                source="llm_map_fact_gap",
                evidence_refs=refs,
                confidence=0.2,
            )
    return None


def _inventory_item(medical_record_map: dict[str, Any], label: str) -> dict[str, Any] | None:
    for item in medical_record_map.get("document_inventory") or []:
        if isinstance(item, dict) and str(item.get("label") or "") == label:
            return item
    return None


def _normalize_progress_text(text: str) -> str:
    lines: list[str] = []
    for line in str(text or "").splitlines():
        compact = re.sub(r"\s+", "", line)
        if not compact:
            continue
        if compact in _PROGRESS_TEMPLATE_TITLE_LINES:
            continue
        if any(compact.startswith(label) for label in _PROGRESS_TEMPLATE_HEADER_LABELS):
            continue
        if re.fullmatch(r"20\d{2}\D+\d{1,2}\D+\d{1,2}\D*\d{0,2}\D*\d{0,2}\D*", compact):
            continue
        lines.append(compact)
    normalized = "".join(lines)
    normalized = re.sub(r"(患者姓名|科室|床号|住院号|性别|年龄)[^，。；;\n]{0,30}", "", normalized)
    normalized = re.sub(r"(医师签名|记录医师|签名|签字)[:：]?[^，。；;\n]{0,20}", "", normalized)
    return normalized


def _resolve_0603_progress_similarity(rule: dict[str, Any], medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    progress_docs = [
        doc
        for doc in medical_record_map.get("documents") or []
        if isinstance(doc, dict)
        and any(_document_matches_label(doc, label) for label in ("首次病程记录", "日常病程记录", "病程记录"))
    ]
    normalized: list[tuple[str, str, str]] = []
    for doc in progress_docs:
        doc_id = str(doc.get("doc_id") or "")
        text = doc_text.get(doc_id, "")
        norm = _normalize_progress_text(text)
        if len(norm) >= 40:
            normalized.append((doc_id, str(doc.get("display_name") or doc_id), norm))
    if len(normalized) < 2:
        return _result_for_rule(
            rule,
            status="pass",
            summary="符合：可比较的病程记录少于两份，未触发两次及以上病程记录相似度≥95%的缺陷条件。",
            reasoning="3.2.2 采用确定性相似度计算；样本数不足时不判复制粘贴。",
            source="deterministic_0603_progress_similarity",
            confidence=0.82,
        )
    best_pair = ("", "")
    best_ratio = 0.0
    for left in range(len(normalized)):
        for right in range(left + 1, len(normalized)):
            ratio = SequenceMatcher(None, normalized[left][2], normalized[right][2]).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_pair = (normalized[left][0], normalized[right][0])
    if best_ratio < 0.95:
        return _result_for_rule(
            rule,
            status="pass",
            summary=f"符合：病程记录最高相似度 {best_ratio:.3f}，未达到≥95%的复制粘贴判定阈值。",
            reasoning=f"确定性计算比较了 {len(normalized)} 份病程/查房记录；最高相似度对应 {best_pair[0]} 与 {best_pair[1]}。",
            source="deterministic_0603_progress_similarity",
            confidence=0.82,
        )
    return _result_for_rule(
        rule,
        status="issue",
        summary=f"不符合：两份病程记录相似度 {best_ratio:.3f}，达到≥95%的复制粘贴判定阈值。",
        reasoning=f"确定性相似度计算命中 {best_pair[0]} 与 {best_pair[1]}。",
        source="deterministic_0603_progress_similarity",
        problem_items=[{"label": "病程记录相似度过高", "detail": f"{best_pair[0]} 与 {best_pair[1]} 最高相似度 {best_ratio:.3f}"}],
        evidence_refs=[
            {"source_kind": "document_quote", "doc_id": best_pair[0], "quote": (doc_text.get(best_pair[0], "")[:120]).strip()},
            {"source_kind": "document_quote", "doc_id": best_pair[1], "quote": (doc_text.get(best_pair[1], "")[:120]).strip()},
        ],
        confidence=0.86,
    )


def _resolve_0603_cover_sheet_fields(rule: dict[str, Any], medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    text = _combined_doc_text(medical_record_map, doc_text, ["病案首页"])
    if not text:
        return None
    extracted = {
        "admission_time": _extract_datetime_after_labels(text, ("入院时间", "入院日期", "入院")),
        "discharge_time": _extract_datetime_after_labels(text, ("出院时间", "出院日期", "出院")),
        "actual_stay_days": _extract_stay_days(text),
        "primary_diagnosis": _extract_primary_diagnosis(text),
    }
    if not all(extracted.values()):
        return None
    summary = (
        f"符合：首页关键字段齐全：入院时间 {_datetime_to_text(extracted['admission_time']['value'])}，"
        f"出院时间 {_datetime_to_text(extracted['discharge_time']['value'])}，"
        f"住院天数 {extracted['actual_stay_days']['value']} 天，"
        f"主要诊断 {extracted['primary_diagnosis']['value']}。"
    )
    return _result_for_rule(
        rule,
        status="pass",
        summary=summary,
        reasoning="3.3.1 只使用病案首页文书及其原页文本抽取，不使用入院记录、出院记录或死亡记录跨文书补齐。",
        source="deterministic_0603_cover_sheet_fields",
        confidence=0.86,
    )


def _validated_doc_ref(doc: dict[str, Any], *, medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    doc_id = str(doc.get("doc_id") or "")
    text = doc_text.get(doc_id, "")
    if not doc_id or not text:
        return None
    quote = next((line.strip() for line in str(text).splitlines() if line.strip()), "")[:160]
    if not quote:
        quote = str(doc.get("display_name") or doc.get("section_type") or doc_id)
    landed, refs, _errors = _validate_evidence_refs(
        [{"source_kind": "document_quote", "doc_id": doc_id, "quote": quote}],
        medical_record_map=medical_record_map,
        doc_text=doc_text,
    )
    return refs[0] if landed and refs else None


def _first_present_doc_for_labels(medical_record_map: dict[str, Any], labels: tuple[str, ...]) -> dict[str, Any] | None:
    for label in labels:
        docs = _docs_matching_label(medical_record_map, label)
        if docs:
            return docs[0]
    return None


def _validated_pattern_ref(
    *,
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
    patterns: tuple[str, ...],
    preferred_labels: tuple[str, ...] = (),
) -> dict[str, Any] | None:
    preferred_doc_ids: list[str] = []
    for label in preferred_labels:
        for doc in _docs_matching_label(medical_record_map, label):
            doc_id = str(doc.get("doc_id") or "")
            if doc_id and doc_id in doc_text and doc_id not in preferred_doc_ids:
                preferred_doc_ids.append(doc_id)
    doc_ids = preferred_doc_ids + [doc_id for doc_id in doc_text if doc_id not in preferred_doc_ids]
    for doc_id in doc_ids:
        text = doc_text.get(doc_id, "")
        compact_text = _compact(text)
        if not compact_text:
            continue
        for pattern in patterns:
            if _compact(pattern) not in compact_text:
                continue
            ref = _validated_text_ref_for_doc(
                doc_id,
                text,
                pattern,
                medical_record_map=medical_record_map,
                doc_text=doc_text,
            )
            if ref:
                return ref
    return None


def _validated_pattern_refs(
    *,
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
    patterns: tuple[str, ...],
    preferred_labels: tuple[str, ...] = (),
    max_refs: int = 4,
) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    preferred_doc_ids: list[str] = []
    for label in preferred_labels:
        for doc in _docs_matching_label(medical_record_map, label):
            doc_id = str(doc.get("doc_id") or "")
            if doc_id and doc_id in doc_text and doc_id not in preferred_doc_ids:
                preferred_doc_ids.append(doc_id)
    doc_ids = preferred_doc_ids + [doc_id for doc_id in doc_text if doc_id not in preferred_doc_ids]
    for doc_id in doc_ids:
        text = doc_text.get(doc_id, "")
        compact_text = _compact(text)
        if not compact_text:
            continue
        for pattern in patterns:
            compact_pattern = _compact(pattern)
            if not compact_pattern or compact_pattern not in compact_text:
                continue
            ref = _validated_text_ref_for_doc(
                doc_id,
                text,
                pattern,
                medical_record_map=medical_record_map,
                doc_text=doc_text,
            )
            if not ref:
                continue
            key = (str(ref.get("doc_id") or ""), _compact(ref.get("quote")))
            if key in seen:
                continue
            seen.add(key)
            refs.append(ref)
            if len(refs) >= max_refs:
                return refs
    return refs


def _fact_from_validated_ref(
    *,
    fact_key: str,
    label: str,
    ref: dict[str, Any] | None,
    value: Any = True,
) -> dict[str, Any] | None:
    if not ref:
        return None
    return {
        "fact_key": fact_key,
        "label": label,
        "value": value,
        "value_text": "存在" if value is True else str(value),
        "doc_id": ref.get("doc_id"),
        "evidence_quote": ref.get("quote"),
        "validation_status": "validated",
    }


def _map_feature(medical_record_map: dict[str, Any], key: str) -> bool:
    for group in ("possible_case_features", "case_features"):
        features = medical_record_map.get(group)
        if isinstance(features, dict) and features.get(key) is True:
            return True
    return False


def _pattern_exists_in_text(text: str, patterns: tuple[str, ...]) -> bool:
    compact_text = _compact(text)
    return any(_compact(pattern) and _compact(pattern) in compact_text for pattern in patterns)


def _has_general_anesthesia_recorded(text: str) -> bool:
    for line in str(text or "").splitlines():
        compact_line = _compact(line)
        if not compact_line or not any(token in compact_line for token in ("麻醉方法", "麻醉方式")):
            continue
        if any(token in compact_line for token in ("局部麻醉", "局麻")):
            continue
        if any(token in compact_line for token in ("全麻", "全身麻醉", "椎管内麻醉")):
            return True
    return False


def _resolve_0603_record_completeness(rule: dict[str, Any], medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    all_text = "\n".join(doc_text.values())
    has_death = _map_feature(medical_record_map, "has_death") or bool(_docs_matching_label(medical_record_map, "死亡记录"))
    has_surgery = _map_feature(medical_record_map, "has_surgery") or bool(_docs_matching_label(medical_record_map, "手术记录"))
    has_rescue = _map_feature(medical_record_map, "has_rescue") or bool(_docs_matching_label(medical_record_map, "抢救记录"))
    has_general_anesthesia = _has_general_anesthesia_recorded(all_text)

    required: list[dict[str, Any]] = [
        {"name": "病案首页", "labels": ("病案首页",)},
        {"name": "入院记录", "labels": ("入院记录",)},
        {"name": "病程记录", "labels": ("首次病程记录", "日常病程记录", "上级医师查房记录", "病程记录")},
        {"name": "医嘱单", "labels": ("医嘱单",)},
        {"name": "体温单", "labels": ("体温单",), "absent_if_no_patterns": ("体温单",)},
    ]
    if has_death:
        required.extend(
            [
                {"name": "死亡记录", "labels": ("死亡记录",)},
                {"name": "死亡病例讨论记录", "labels": ("死亡病例讨论记录",)},
            ]
        )
    else:
        required.append({"name": "出院记录", "labels": ("出院记录",)})
    if has_rescue:
        required.append({"name": "抢救记录", "labels": ("抢救记录",)})
    if has_death or has_rescue or any(token in _compact(all_text) for token in ("病危", "病重")):
        required.append({"name": "病危（重）通知书", "patterns": ("病危病重通知书", "病危通知书", "病重通知书"), "preferred_labels": ("知情同意书",)})
    if has_surgery:
        required.extend(
            [
                {"name": "手术记录", "labels": ("手术记录",)},
                {"name": "手术安全核查记录", "labels": ("手术安全核查表", "手术安全核查记录")},
                {"name": "手术清点记录", "labels": ("手术物品清点记录", "手术清点记录")},
                {
                    "name": "手术/操作知情同意书",
                    "patterns": (
                        "手术知情同意书",
                        "手术同意书",
                        "操作同意书",
                        "操作知情同意书",
                        "入住重症医学科（ICU）知情同意书",
                        "深静脉置管术知情同意书",
                        "气管插管和机械通气知情同意书",
                    ),
                    "preferred_labels": ("知情同意书", "授权委托书"),
                },
            ]
        )
    if has_general_anesthesia:
        required.extend(
            [
                {"name": "麻醉同意书", "patterns": ("麻醉同意书", "麻醉知情同意书"), "preferred_labels": ("知情同意书",)},
                {"name": "麻醉术前访视记录", "labels": ("麻醉术前访视记录",)},
                {"name": "麻醉记录", "labels": ("麻醉记录",)},
                {"name": "麻醉术后访视记录", "labels": ("麻醉术后访视记录",)},
            ]
        )

    present_refs: list[dict[str, Any]] = []
    present_names: list[str] = []
    missing: list[str] = []
    uncertain: list[str] = []
    review_notes: list[str] = []
    for item in required:
        name = str(item.get("name") or "")
        ref: dict[str, Any] | None = None
        labels = tuple(str(label) for label in item.get("labels") or ())
        if labels:
            doc = _first_present_doc_for_labels(medical_record_map, labels)
            if doc:
                ref = _validated_doc_ref(doc, medical_record_map=medical_record_map, doc_text=doc_text)
        patterns = tuple(str(pattern) for pattern in item.get("patterns") or ())
        if ref is None and patterns:
            ref = _validated_pattern_ref(
                medical_record_map=medical_record_map,
                doc_text=doc_text,
                patterns=patterns,
                preferred_labels=tuple(str(label) for label in item.get("preferred_labels") or ()),
            )
        if ref:
            present_refs.append(ref)
            present_names.append(name)
            continue
        inventory = _inventory_item(medical_record_map, labels[0]) if labels else None
        absent_patterns = tuple(str(pattern) for pattern in item.get("absent_if_no_patterns") or ())
        if inventory and inventory.get("status") == "absent" and (
            inventory.get("confidence_level") == "high"
            or (absent_patterns and not _pattern_exists_in_text(all_text, absent_patterns))
        ):
            missing.append(name)
        else:
            uncertain.append(name)

    if has_surgery:
        surgery_consent_ref = _validated_pattern_ref(
            medical_record_map=medical_record_map,
            doc_text=doc_text,
            patterns=("手术知情同意书", "手术同意书"),
            preferred_labels=("知情同意书",),
        )
        safety_check_ref = _validated_pattern_ref(
            medical_record_map=medical_record_map,
            doc_text=doc_text,
            patterns=("手术知情同意:是", "手术知情同意：是"),
            preferred_labels=("手术安全核查表", "手术安全核查记录"),
        )
        if not surgery_consent_ref and safety_check_ref:
            present_refs.append(safety_check_ref)
            review_notes.append("未找到肛门病损切除术对应的独立手术同意书；手术安全核查表显示“手术知情同意：是”。")

    evidence_refs = present_refs[:10]
    if not missing and not uncertain and len(evidence_refs) >= 4:
        return _result_for_rule(
            rule,
            status="pass",
            summary=(
                "符合：已找到本例适用的必需诊疗记录文书："
                + "、".join(dict.fromkeys(present_names))
                + "。"
            ),
            reasoning="3.1.1 按病例类型裁剪必需文书：死亡病例不要求普通出院记录，局麻病例不要求全麻相关麻醉文书；仅对当前病例实际适用的文书判断完整性。",
            source="deterministic_0603_record_completeness",
            evidence_refs=evidence_refs,
            confidence=0.82,
        )
    excluded_notes = []
    if has_death:
        excluded_notes.append("本例为死亡病例，普通出院记录不作为必需项")
    if not has_general_anesthesia:
        excluded_notes.append("本例未见全麻/椎管内麻醉，麻醉记录和麻醉术前/术后访视不作为必需项")
    found_text = "已找到：" + "、".join(dict.fromkeys(present_names)) + "。" if present_names else ""
    missing_text = "未找到：" + "、".join(missing) + "。" if missing else ""
    uncertain_text = "需复核：" + "、".join(uncertain) + "。" if uncertain else ""
    review_note_text = "".join(review_notes)
    excluded_text = "不适用项：" + "；".join(excluded_notes) + "。" if excluded_notes else ""
    if missing:
        return _result_for_rule(
            rule,
            status="issue",
            summary="不符合：" + missing_text + found_text + uncertain_text + review_note_text + excluded_text,
            reasoning="3.1.1 已按病例类型裁剪必需文书清单；对已找到的文书给出正向说明，对未找到的适用文书直接列明，不把不适用文书算作缺陷。",
            source="deterministic_0603_record_completeness_missing",
            problem_items=[{"label": f"缺少{name}", "detail": f"未在病历地图、OCR 文本或原始切分 section 中找到独立{name}文书。"} for name in missing],
            evidence_refs=evidence_refs,
            confidence=0.68,
        )
    return _result_for_rule(
        rule,
        status="review_needed",
        summary="需复核：" + found_text + uncertain_text + review_note_text + excluded_text,
        reasoning="3.1.1 已按病例类型裁剪必需文书清单；当前没有明确缺失证据，但仍有适用文书未被自动稳定确认。",
        source="deterministic_0603_record_completeness_gap",
        evidence_refs=evidence_refs,
        confidence=0.25,
    )


def _resolve_0603_first_course_traceability(rule: dict[str, Any], medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    admission_docs = _docs_matching_label(medical_record_map, "入院记录") or _docs_matching_label(medical_record_map, "病案首页")
    progress_docs = _docs_matching_label(medical_record_map, "首次病程记录")
    admission_doc_id = str((admission_docs[0] or {}).get("doc_id") or "") if admission_docs else ""
    progress_doc_id = str((progress_docs[0] or {}).get("doc_id") or "") if progress_docs else ""
    admission_text = _combined_doc_text(medical_record_map, doc_text, ["病案首页", "入院记录"])
    progress_text = _combined_doc_text(medical_record_map, doc_text, ["首次病程记录"])
    admission = _extract_datetime_after_labels(admission_text, ("入院时间", "入院日期", "入院"))
    first_progress = _extract_datetime_after_labels(progress_text, ("记录时间", "首次病程记录时间", "记录日期"))
    if admission and first_progress:
        delta_hours = (first_progress["value"] - admission["value"]).total_seconds() / 3600.0
        if delta_hours > 8:
            evidence_refs = [
                {"source_kind": "document_quote", "doc_id": admission_doc_id, "quote": admission["quote"]},
                {"source_kind": "document_quote", "doc_id": progress_doc_id, "quote": first_progress["quote"]},
            ]
            evidence_refs = [ref for ref in evidence_refs if ref.get("doc_id") and ref.get("quote")]
            if len(evidence_refs) < 2:
                return None
            return _result_for_rule(
                rule,
                status="issue",
                summary=f"不符合：首次病程记录距入院时间约 {delta_hours:.1f} 小时，超过8小时。",
                reasoning="2.1.2 规则要求首次病程记录时间-入院时间>8小时才判不符合。",
                source="deterministic_0603_first_course_traceability",
                problem_items=[{"label": "首次病程记录超8小时", "detail": f"入院 {_datetime_to_text(admission['value'])}，首程 {_datetime_to_text(first_progress['value'])}"}],
                evidence_refs=evidence_refs,
                confidence=0.84,
            )
    return _result_for_rule(
        rule,
        status="pass",
        summary="符合：未取得首次病程记录晚于入院8小时的明确证据，按规则“其他情况默认符合”处理。",
        reasoning="2.1.2 明确只有首次病程记录时间-入院时间>8小时才判不符合；不能证明超时则默认符合。",
        source="deterministic_0603_first_course_traceability_default_pass",
        confidence=0.78,
    )


def _resolve_0603_death_discharge_instruction_na(rule: dict[str, Any], medical_record_map: dict[str, Any]) -> dict[str, Any] | None:
    features = medical_record_map.get("possible_case_features") or {}
    if features.get("has_death") is not True:
        return None
    return _result_for_rule(
        rule,
        status="na",
        summary="不适用：病历地图提示本次住院为死亡病例，未形成出院带药或常规出院医嘱场景。",
        reasoning="1.2.2 检查出院医嘱及出院带药用法用量；死亡病例没有带药出院业务场景，因此不作为缺陷或需复核项。",
        source="deterministic_0603_death_no_discharge_instruction",
        confidence=0.82,
    )


def _all_case_text(doc_text: dict[str, str]) -> str:
    return "\n".join(str(text or "") for text in doc_text.values())


def _has_any_text(text: str, tokens: tuple[str, ...]) -> bool:
    compact_text = _compact(text)
    return any(_compact(token) and _compact(token) in compact_text for token in tokens)


def _has_surgery_or_operation(medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> bool:
    all_text = _all_case_text(doc_text)
    return (
        _map_feature(medical_record_map, "has_surgery")
        or bool(_docs_matching_label(medical_record_map, "手术记录"))
        or bool(_docs_matching_label(medical_record_map, "有创诊疗操作记录"))
        or _has_any_text(all_text, ("手术名称", "手术记录", "手术安全核查", "有创诊疗操作", "穿刺记录", "置管记录", "治疗性操作", "诊断性操作"))
    )


def _has_critical_or_serious(medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> bool:
    return _map_feature(medical_record_map, "has_critical_notice") or _has_any_text(_all_case_text(doc_text), ("病危", "病重"))


def _has_rescue_case(medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> bool:
    return _map_feature(medical_record_map, "has_rescue") or bool(_docs_matching_label(medical_record_map, "抢救记录")) or _has_any_text(_all_case_text(doc_text), ("抢救记录", "抢救时间", "抢救过程"))


def _has_special_drug_case(medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> bool:
    # 1.7.3/1.7.4 的触发条件是“医嘱中有特殊药物/特殊使用级抗菌药”。
    # 诊断里出现“化疗后”等病史词不能单独触发该规则，否则会把不适用项送进 LLM 复核。
    scoped_text = _combined_doc_text(
        medical_record_map,
        doc_text,
        ["医嘱单", "医嘱"],
    )
    return bool(scoped_text and _has_any_text(scoped_text, _SPECIAL_DRUG_TOKENS))


def _has_difficult_discussion_case(medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> bool:
    return bool(_docs_matching_label(medical_record_map, "疑难病例讨论记录")) or _has_any_text(_all_case_text(doc_text), ("疑难病例讨论", "疑难讨论"))


def _na_result(rule: dict[str, Any], *, summary: str, reasoning: str, source: str) -> dict[str, Any]:
    return _result_for_rule(
        rule,
        status="na",
        summary=summary,
        reasoning=reasoning,
        source=source,
        confidence=0.82,
    )


def _resolve_0603_condition_not_applicable(rule: dict[str, Any], medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    code = _rule_code(rule)
    has_surgery = _has_surgery_or_operation(medical_record_map, doc_text)
    if code in {"1.4.2", "1.4.3"} and not has_surgery:
        return _na_result(
            rule,
            summary="不适用：病历地图和原文未提示本次住院存在手术或有创操作，本操作相关检查点不适用。",
            reasoning="1.4 类规则以存在治疗性/诊断性操作为前提；未见操作证据时不作为缺陷或需复核项。",
            source="deterministic_0603_no_operation_not_applicable",
        )
    if code in {"1.5.1", "1.5.2", "2.2.1", "3.3.3"} and not has_surgery:
        return _na_result(
            rule,
            summary="不适用：病历地图和原文未提示本次住院存在手术，本手术相关检查点不适用。",
            reasoning="手术讨论、安全核查、术者查房和首页手术操作填写均以存在手术为前提；未见手术证据时不作为缺陷或需复核项。",
            source="deterministic_0603_no_surgery_not_applicable",
        )
    if code == "1.5.3" and not _has_general_anesthesia_recorded(_all_case_text(doc_text)):
        return _na_result(
            rule,
            summary="不适用：原文未见全麻或椎管内麻醉记录，麻醉术前/术后访视及麻醉记录检查点不适用。",
            reasoning="1.5.3 以全麻或椎管内麻醉患者为适用前提；未见该类麻醉方式时不作为缺陷或需复核项。",
            source="deterministic_0603_no_general_anesthesia_not_applicable",
        )
    if code == "1.8.3" and not _has_critical_or_serious(medical_record_map, doc_text):
        return _na_result(
            rule,
            summary="不适用：病历地图和原文未提示本次住院下达病危或病重，本危重护理记录检查点不适用。",
            reasoning="1.8.3 以存在病危/病重医嘱或通知为前提；未见相关证据时不作为缺陷或需复核项。",
            source="deterministic_0603_no_critical_notice_not_applicable",
        )
    if code == "2.4.2" and not _has_difficult_discussion_case(medical_record_map, doc_text):
        return _na_result(
            rule,
            summary="不适用：病历地图和原文未提示本次住院存在疑难病例讨论记录，本讨论成员和主持签字检查点不适用。",
            reasoning="2.4.2 针对疑难病例讨论记录进行核查；未见疑难讨论场景时不作为缺陷或需复核项。",
            source="deterministic_0603_no_difficult_discussion_not_applicable",
        )
    if code == "2.5.2" and not _has_rescue_case(medical_record_map, doc_text):
        return _na_result(
            rule,
            summary="不适用：病历地图和原文未提示本次住院存在抢救记录，本抢救记录时限检查点不适用。",
            reasoning="2.5.2 以存在抢救记录为前提；未见抢救场景时不作为缺陷或需复核项。",
            source="deterministic_0603_no_rescue_not_applicable",
        )
    if code in {"1.7.3", "1.7.4"} and not _has_special_drug_case(medical_record_map, doc_text):
        return _na_result(
            rule,
            summary="不适用：医嘱和病程原文未提示特殊使用级抗菌药物、抗肿瘤药物、靶向药物等特殊药物使用，本特殊药物相关检查点不适用。",
            reasoning="1.7.3/1.7.4 以存在特殊药物或特殊使用级抗菌药物为前提；未见相关药物证据时不作为缺陷或需复核项。",
            source="deterministic_0603_no_special_drug_not_applicable",
        )
    if code == "3.4.3" and not has_surgery and not _map_feature(medical_record_map, "has_transfusion"):
        return _na_result(
            rule,
            summary="不适用：病历地图和原文未提示本次住院存在手术或输血治疗，本替代方案告知检查点不适用。",
            reasoning="3.4.3 以手术或输血治疗知情同意为前提；未见手术或输血治疗证据时不作为缺陷或需复核项。",
            source="deterministic_0603_no_surgery_or_transfusion_not_applicable",
        )
    return None


def _find_discharge_followup_instruction(doc_text: dict[str, str]) -> tuple[str, str] | None:
    for doc_id, text in doc_text.items():
        raw_text = str(text or "")
        if not raw_text:
            continue
        for match in re.finditer(r"出院医嘱\s*[:：]?", raw_text):
            window = raw_text[match.start(): match.start() + 260]
            if any(token in window for token in ("复诊", "复查", "随诊", "随访")):
                quote = window.strip()
                quote = quote[:180].strip()
                return str(doc_id), quote
    return None


def _resolve_0603_discharge_followup_instruction(rule: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    found = _find_discharge_followup_instruction(doc_text)
    if not found:
        return None
    doc_id, quote = found
    return _result_for_rule(
        rule,
        status="pass",
        summary="符合：原文出院医嘱中已出现复诊/复查/随诊类告知。",
        reasoning="1.2.3 检查规则为“有复诊、复查、随诊医嘱即算符合”；本条只在出院医嘱附近找到复诊/复查/随诊/随访字样时直出符合，未找到时不据此判不符合。",
        source="deterministic_0603_discharge_followup_instruction",
        evidence_refs=[{"source_kind": "document_quote", "doc_id": doc_id, "quote": quote}],
        confidence=0.84,
    )


def _consultation_docs(medical_record_map: dict[str, Any]) -> list[dict[str, Any]]:
    return _docs_matching_label(medical_record_map, "会诊记录")


def _progress_docs(medical_record_map: dict[str, Any]) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for label in ("首次病程记录", "日常病程记录", "上级医师查房记录", "病程记录"):
        for doc in _docs_matching_label(medical_record_map, label):
            doc_id = str(doc.get("doc_id") or "")
            if doc_id and all(str(existing.get("doc_id") or "") != doc_id for existing in docs):
                docs.append(doc)
    return docs


def _resolve_0603_consultation_recorded_in_progress(rule: dict[str, Any], medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    consultation_docs = _consultation_docs(medical_record_map)
    if not consultation_docs and not _map_feature(medical_record_map, "has_consultation"):
        return _na_result(
            rule,
            summary="不适用：病历地图和原文未提示本次住院存在会诊记录，本会诊记入病程检查点不适用。",
            reasoning="1.10.3 以存在会诊为前提；未见会诊记录时不作为缺陷或需复核项。",
            source="deterministic_0603_no_consultation_not_applicable",
        )
    progress_docs = _progress_docs(medical_record_map)
    if not progress_docs:
        refs = [
            ref
            for doc in consultation_docs[:2]
            for ref in [_validated_doc_ref(doc, medical_record_map=medical_record_map, doc_text=doc_text)]
            if ref
        ]
        return _result_for_rule(
            rule,
            status="review_needed",
            summary=f"需复核：已找到 {len(consultation_docs)} 份会诊记录，但未稳定识别到可用于核对的病程记录全文，不能自动确认会诊是否记入病程。",
            reasoning="1.10.3 需要同时看到会诊记录和病程记录；当前缺少病程记录来源，系统不输出符合或不符合。",
            source="deterministic_0603_consultation_progress_gap",
            evidence_refs=refs,
            confidence=0.25,
        )
    progress_refs = _validated_pattern_refs(
        medical_record_map=medical_record_map,
        doc_text=doc_text,
        patterns=("会诊", "请会诊", "会诊意见"),
        preferred_labels=("首次病程记录", "日常病程记录", "上级医师查房记录", "病程记录"),
        max_refs=8,
    )
    consult_refs = [
        ref
        for doc in consultation_docs[:4]
        for ref in [_validated_doc_ref(doc, medical_record_map=medical_record_map, doc_text=doc_text)]
        if ref
    ]
    if consultation_docs and progress_refs and len(progress_refs) >= min(len(consultation_docs), 1):
        return _result_for_rule(
            rule,
            status="pass",
            summary=f"符合：已找到 {len(consultation_docs)} 份会诊记录，并在病程记录中找到会诊处置相关记录。",
            reasoning="系统用会诊记录文书数量和病程记录中的会诊关键词/处置片段进行核对；当前可落地证据显示会诊已记入病程。",
            source="deterministic_0603_consultation_recorded_in_progress",
            evidence_refs=[*consult_refs[:3], *progress_refs[:4]],
            confidence=0.78,
        )
    return _result_for_rule(
        rule,
        status="review_needed",
        summary=f"需复核：已找到 {len(consultation_docs)} 份会诊记录，但没有在病程记录中自动找到可校验的会诊处置片段。",
        reasoning="1.10.3 需要核对会诊记录是否同步记入病程；当前不能证明已记录，也不能仅凭未召回片段判定不符合。",
        source="deterministic_0603_consultation_progress_gap",
        evidence_refs=consult_refs[:4],
        confidence=0.25,
    )


def _resolve_0603_diagnosis_consistency(rule: dict[str, Any], medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    facts = _facts_by_key(medical_record_map)
    primary_fact = next(
        (
            fact
            for fact in facts.get("cover_sheet_primary_diagnosis") or []
            if str(fact.get("validation_status") or "") == "validated"
        ),
        None,
    )
    death_case_result = _diagnosis_consistency_for_death_case(
        rule,
        primary_fact=primary_fact,
        medical_record_map=medical_record_map,
        doc_text=doc_text,
    )
    if death_case_result:
        return death_case_result
    cover_text = _combined_doc_text(medical_record_map, doc_text, ["病案首页"])
    discharge_text = _combined_doc_text(medical_record_map, doc_text, ["出院记录"])
    primary_sources = [cover_text, str((primary_fact or {}).get("value_text") or ""), str((primary_fact or {}).get("evidence_quote") or "")]
    primary_terms: list[str] = []
    for source in primary_sources:
        for term in _primary_diagnosis_terms_from_text(source):
            if term not in primary_terms:
                primary_terms.append(term)
    if not primary_terms:
        return None
    primary_refs = _validated_fact_refs([primary_fact] if primary_fact else [], medical_record_map=medical_record_map, doc_text=doc_text)
    compact_discharge = _compact(discharge_text)
    if not compact_discharge:
        refs = primary_refs
        return _result_for_rule(
            rule,
            status="review_needed",
            summary="需复核：已找到病案首页主要诊断，但未稳定取得出院记录全文，不能自动核对首页主要诊断与出院诊断是否一致。",
            reasoning="3.3.2 需要病案首页和出院记录两侧都有可落地原文证据；当前缺少出院记录来源。",
            source="llm_map_fact_gap",
            evidence_refs=refs,
            confidence=0.2,
        )
    for term in primary_terms:
        if _compact(term) not in compact_discharge:
            continue
        discharge_doc = _docs_matching_label(medical_record_map, "出院记录")
        discharge_ref = None
        for doc in discharge_doc:
            doc_id = str(doc.get("doc_id") or "")
            discharge_ref = _validated_text_ref_for_doc(doc_id, doc_text.get(doc_id, ""), term, medical_record_map=medical_record_map, doc_text=doc_text)
            if discharge_ref:
                break
        refs = [*primary_refs, *([discharge_ref] if discharge_ref else [])]
        if len(refs) >= 2:
            return _result_for_rule(
                rule,
                status="pass",
                summary=f"符合：病案首页主要诊断“{term}”可在出院记录诊断中找到。",
                reasoning="系统用病案首页主要诊断与出院记录诊断原文进行比对；两侧诊断文本可落地且匹配。",
                source="deterministic_0603_discharge_diagnosis_consistency",
                evidence_refs=refs,
                confidence=0.84,
            )
    return _result_for_rule(
        rule,
        status="review_needed",
        summary=f"需复核：已找到病案首页主要诊断（{_join_cn(primary_terms)}），也取得了出院记录全文，但没有自动确认两侧诊断文本完全匹配。",
        reasoning="诊断一致性需要临床语义和编码选择判断；当前未形成可直接判为符合或不符合的稳定证据。",
        source="deterministic_0603_diagnosis_consistency_gap",
        evidence_refs=primary_refs,
        confidence=0.25,
    )


def _resolve_0603_progress_interval(rule: dict[str, Any], medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    progress_docs = [
        doc
        for doc in medical_record_map.get("documents") or []
        if isinstance(doc, dict)
        and any(_document_matches_label(doc, label) for label in ("首次病程记录", "日常病程记录", "病程记录", "上级医师查房记录"))
    ]
    if not progress_docs:
        return _result_for_rule(
            rule,
            status="review_needed",
            summary="需复核：未稳定识别到病程记录全文，不能自动计算病程记录间隔。",
            reasoning="病程记录频次和间隔必须基于完整病程记录时间序列计算；当前缺少病程记录来源。",
            source="deterministic_0603_progress_interval_gap",
            confidence=0.2,
        )
    all_text = "\n".join(doc_text.values())
    admission = _extract_datetime_after_labels(all_text, ("入院时间", "入院日期", "入院"))
    endpoint = _extract_datetime_after_labels(all_text, ("死亡时间", "出院时间", "出院日期", "出院"))
    if not admission or not endpoint:
        return _result_for_rule(
            rule,
            status="review_needed",
            summary="需复核：未同时自动找到入院时间和出院/死亡时间，不能确定病程记录检查区间。",
            reasoning="病程记录间隔计算需要入院时间、离院/死亡时间和病程记录时间序列；当前时间边界不完整。",
            source="deterministic_0603_progress_interval_gap",
            confidence=0.2,
        )
    start_date = admission["value"].date()
    end_date = endpoint["value"].date()
    if end_date < start_date:
        return None

    dated_items: list[dict[str, Any]] = []
    for doc in progress_docs:
        doc_id = str(doc.get("doc_id") or "")
        for item in _extract_timed_datetimes(doc_text.get(doc_id, "")):
            item_date = item["value"].date()
            if start_date <= item_date <= end_date:
                dated_items.append({**item, "doc_id": doc_id, "date": item_date})
    if len(dated_items) < 2:
        return _result_for_rule(
            rule,
            status="review_needed",
            summary="需复核：已找到住院时间边界，但可校验的病程记录时间少于2个，不能自动计算最大间隔。",
            reasoning="病程记录间隔计算需要至少两个可落地的病程记录时间点。",
            source="deterministic_0603_progress_interval_gap",
            confidence=0.2,
        )

    by_date: dict[date, dict[str, Any]] = {}
    for item in sorted(dated_items, key=lambda value: value["value"]):
        by_date.setdefault(item["date"], item)
    dates = sorted(by_date)
    def refs_for_dates(selected_dates: list[date]) -> list[dict[str, Any]]:
        refs: list[dict[str, Any]] = []
        for selected_date in selected_dates:
            item = by_date.get(selected_date)
            if not item:
                continue
            doc_id = str(item.get("doc_id") or "")
            quote = str(item.get("quote") or "")
            if not doc_id or not quote:
                continue
            landed, validated, _errors = _validate_evidence_refs(
                [{"source_kind": "document_quote", "doc_id": doc_id, "quote": quote}],
                medical_record_map=medical_record_map,
                doc_text=doc_text,
            )
            if landed:
                refs.extend(validated)
        return refs

    if (dates[0] - start_date).days > 3:
        return _result_for_rule(
            rule,
            status="issue",
            summary=f"不符合：入院后首个可校验病程记录日期为 {dates[0].isoformat()}，距入院日期超过3天。",
            reasoning="2.2.2/3.2.1 采用确定性日期间隔计算；入院后超过3天无病程记录时判为不符合。",
            source="deterministic_0603_progress_interval",
            problem_items=[{"label": "入院后病程记录间隔超过3天", "detail": f"入院 {start_date.isoformat()}，首个病程记录 {dates[0].isoformat()}"}],
            evidence_refs=refs_for_dates([dates[0]]),
            confidence=0.82,
        )
    if (end_date - dates[-1]).days > 1:
        return _result_for_rule(
            rule,
            status="issue",
            summary=f"不符合：离院/死亡前最后一个可校验病程记录日期为 {dates[-1].isoformat()}，距结束日期超过1天。",
            reasoning="2.2.2/3.2.1 采用确定性日期间隔计算；出院前一日或当日无病程记录时判为不符合。",
            source="deterministic_0603_progress_interval",
            problem_items=[{"label": "出院前一日或当日无病程记录", "detail": f"最后病程记录 {dates[-1].isoformat()}，结束 {end_date.isoformat()}"}],
            evidence_refs=refs_for_dates([dates[-1]]),
            confidence=0.82,
        )
    max_gap = max((right - left).days for left, right in zip(dates, dates[1:])) if len(dates) > 1 else 0
    if max_gap > 3:
        left, right = max(zip(dates, dates[1:]), key=lambda pair: (pair[1] - pair[0]).days)
        return _result_for_rule(
            rule,
            status="issue",
            summary=f"不符合：病程记录相邻日期最大间隔 {max_gap} 天，超过3天要求。",
            reasoning="2.2.2/3.2.1 采用确定性日期间隔计算；相邻病程记录超过3天时判为不符合。",
            source="deterministic_0603_progress_interval",
            problem_items=[{"label": "病程记录间隔超过3天", "detail": f"{left.isoformat()} 至 {right.isoformat()} 间隔 {max_gap} 天"}],
            evidence_refs=refs_for_dates([left, right]),
            confidence=0.84,
        )
    return _result_for_rule(
        rule,
        status="pass",
        summary=f"符合：病程/查房记录日期覆盖 {start_date.isoformat()} 至 {end_date.isoformat()}，相邻记录最大间隔 {max_gap} 天，未超过3天。",
        reasoning="2.2.2 采用确定性日期间隔计算；仅使用病程记录/查房记录中带日期和时间的记录时间，避免把检验日期误当作病程日期。",
        source="deterministic_0603_progress_interval",
        evidence_refs=refs_for_dates([dates[0], dates[-1]]),
        confidence=0.84,
    )


def _resolve_0603_progress_timeliness(rule: dict[str, Any], medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    all_text = _all_case_text(doc_text)
    admission_text = _combined_doc_text(medical_record_map, doc_text, ["病案首页", "入院记录"])
    first_progress_text = _combined_doc_text(medical_record_map, doc_text, ["首次病程记录"])
    admission = _extract_datetime_after_labels(admission_text or all_text, ("入院时间", "入院日期", "入院"))
    admission_record = _extract_datetime_after_labels(admission_text, ("记录时间", "记录日期"))
    first_progress = _extract_datetime_after_labels(first_progress_text, ("记录时间", "首次病程记录时间", "记录日期"))
    if not admission:
        return _result_for_rule(
            rule,
            status="review_needed",
            summary="需复核：未自动找到入院时间，不能计算入院记录和首次病程记录是否及时。",
            reasoning="3.2.1 需要入院时间作为计算起点；当前缺少可落地入院时间。",
            source="deterministic_0603_progress_timeliness_gap",
            confidence=0.2,
        )
    refs: list[dict[str, Any]] = []
    for label, item in (("入院时间", admission), ("入院记录记录时间", admission_record), ("首次病程记录时间", first_progress)):
        if not item:
            continue
        ref = _validated_pattern_ref(
            medical_record_map=medical_record_map,
            doc_text=doc_text,
            patterns=(str(item.get("quote") or item.get("label") or label),),
            preferred_labels=("病案首页", "入院记录", "首次病程记录"),
        )
        if ref:
            refs.append(ref)
    problems: list[dict[str, Any]] = []
    if admission_record:
        admission_delta = (admission_record["value"] - admission["value"]).total_seconds() / 3600.0
        if admission_delta > 24:
            problems.append({"label": "入院记录完成超过24小时", "detail": f"入院 {_datetime_to_text(admission['value'])}，入院记录 {_datetime_to_text(admission_record['value'])}"})
    if first_progress:
        first_delta = (first_progress["value"] - admission["value"]).total_seconds() / 3600.0
        if first_delta > 8:
            problems.append({"label": "首次病程记录超过8小时", "detail": f"入院 {_datetime_to_text(admission['value'])}，首程 {_datetime_to_text(first_progress['value'])}"})
    interval_result = _resolve_0603_progress_interval(rule, medical_record_map, doc_text)
    if interval_result and interval_result.get("status") == "issue":
        problems.extend([item for item in interval_result.get("problem_items") or [] if isinstance(item, dict)])
        refs.extend([ref for ref in interval_result.get("evidence_refs") or [] if isinstance(ref, dict)])
    if problems:
        return _result_for_rule(
            rule,
            status="issue",
            summary="不符合：" + "；".join(str(item.get("detail") or item.get("label") or "") for item in problems),
            reasoning="3.2.1 采用确定性时间计算：入院记录需24小时内完成，首次病程记录需8小时内完成，病程记录间隔按日期序列计算。",
            source="deterministic_0603_progress_timeliness",
            problem_items=problems,
            evidence_refs=refs,
            confidence=0.82,
        )
    if admission_record and first_progress and interval_result and interval_result.get("status") == "pass":
        return _result_for_rule(
            rule,
            status="pass",
            summary="符合：已自动核对入院记录、首次病程记录和病程记录间隔，未发现超时或超过3天无病程记录。",
            reasoning="3.2.1 采用确定性时间计算；当前入院记录、首次病程记录和病程记录间隔均符合规则要求。",
            source="deterministic_0603_progress_timeliness",
            evidence_refs=refs + [ref for ref in interval_result.get("evidence_refs") or [] if isinstance(ref, dict)],
            confidence=0.84,
        )
    return _result_for_rule(
        rule,
        status="review_needed",
        summary="需复核：已找到部分时间信息，但未能同时确认入院记录时间、首次病程记录时间和完整病程记录时间序列。",
        reasoning="3.2.1 需要多个时间点同时可落地；当前只能完成部分校验。",
        source="deterministic_0603_progress_timeliness_gap",
        evidence_refs=refs,
        confidence=0.25,
    )


def _resolve_0603_rescue_record_timeliness(rule: dict[str, Any], medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    if not _has_rescue_case(medical_record_map, doc_text):
        return None
    rescue_text = _combined_doc_text(medical_record_map, doc_text, ["抢救记录"])
    if not rescue_text:
        return _result_for_rule(
            rule,
            status="review_needed",
            summary="需复核：病历提示存在抢救，但未稳定取得抢救记录全文，不能自动计算抢救记录时限。",
            reasoning="2.5.2 需要抢救记录原文中的记录时间、抢救时间点和签名信息。",
            source="deterministic_0603_rescue_record_gap",
            confidence=0.25,
        )
    record_time = _extract_datetime_after_labels(rescue_text, ("记录时间", "记录日期"))
    timed_items = _extract_timed_datetimes(rescue_text)
    end_item = _extract_datetime_after_labels(rescue_text, ("死亡时间",)) or (timed_items[-1] if timed_items else None)
    signature_ref = _validated_pattern_ref(
        medical_record_map=medical_record_map,
        doc_text=doc_text,
        patterns=("签名", "签字", "记录医师", "主持抢救"),
        preferred_labels=("抢救记录",),
    )
    if not record_time or not end_item:
        return _result_for_rule(
            rule,
            status="review_needed",
            summary="需复核：已取得抢救记录，但未同时自动确认记录时间和抢救结束/死亡/最后时间点，不能计算是否6小时内补记。",
            reasoning="2.5.2 的6小时判断必须有两个可落地时间点。",
            source="deterministic_0603_rescue_record_gap",
            confidence=0.25,
        )
    delta_hours = abs((record_time["value"] - end_item["value"]).total_seconds()) / 3600.0
    refs = _validated_pattern_refs(
        medical_record_map=medical_record_map,
        doc_text=doc_text,
        patterns=(str(record_time.get("quote") or ""), str(end_item.get("quote") or "")),
        preferred_labels=("抢救记录",),
        max_refs=3,
    )
    if signature_ref:
        refs.append(signature_ref)
    if delta_hours <= 6 and signature_ref:
        return _result_for_rule(
            rule,
            status="pass",
            summary=f"符合：抢救记录记录时间具体到分钟，记录时间与抢救/死亡相关时间点相差约 {delta_hours:.1f} 小时，且已找到签名线索。",
            reasoning="系统用抢救记录原文中的时间点计算6小时要求，并检查记录中是否有签名/记录医师线索。",
            source="deterministic_0603_rescue_record_timeliness",
            evidence_refs=refs,
            confidence=0.82,
        )
    if delta_hours > 6:
        return _result_for_rule(
            rule,
            status="issue",
            summary=f"不符合：抢救记录记录时间与抢救/死亡相关时间点相差约 {delta_hours:.1f} 小时，超过6小时要求。",
            reasoning="系统用抢救记录原文中的时间点计算6小时要求。",
            source="deterministic_0603_rescue_record_timeliness",
            problem_items=[{"label": "抢救记录超过6小时补记", "detail": f"时间差约 {delta_hours:.1f} 小时"}],
            evidence_refs=refs,
            confidence=0.82,
        )
    return _result_for_rule(
        rule,
        status="review_needed",
        summary="需复核：抢救记录时间在6小时内，但未自动找到主持抢救人员或记录人员签名线索。",
        reasoning="2.5.2 同时要求记录时间和签名；当前时间可计算，签名部分仍需人工核对。",
        source="deterministic_0603_rescue_record_gap",
        evidence_refs=refs,
        confidence=0.25,
    )


def _resolve_0603_alternative_plan(rule: dict[str, Any], medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> dict[str, Any] | None:
    ref = _validated_pattern_ref(
        medical_record_map=medical_record_map,
        doc_text=doc_text,
        patterns=("替代方案", "替代医疗方案", "其他治疗方案"),
        preferred_labels=("知情同意书", "授权委托书"),
    )
    if ref:
        return _result_for_rule(
            rule,
            status="pass",
            summary="符合：知情同意相关文书中已找到“替代方案”或“替代医疗方案”告知内容。",
            reasoning="3.4.3 只在手术或输血知情同意场景下检查替代方案；当前替代方案文字有可落地原文证据。",
            source="deterministic_0603_alternative_plan",
            evidence_refs=[ref],
            confidence=0.82,
        )
    return None


def _resolve_0603_conditional_na(rule: dict[str, Any], medical_record_map: dict[str, Any]) -> dict[str, Any] | None:
    code = _rule_code(rule)
    features = medical_record_map.get("possible_case_features") if isinstance(medical_record_map.get("possible_case_features"), dict) else {}
    if code in {"1.11.2", "1.11.3"} and not bool(features.get("has_transfusion")):
        return _result_for_rule(
            rule,
            status="na",
            summary="不适用：病历地图和全文未提示本次住院存在输血治疗，本输血相关检查点不适用。",
            reasoning="输血一致性、输血记录完整性和输血不良反应监测均以存在输血治疗为前提。",
            source="deterministic_0603_transfusion_not_applicable",
            confidence=0.82,
        )
    return None


def _resolve_0603_deterministic_rule(
    rule: dict[str, Any],
    *,
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
) -> dict[str, Any] | None:
    code = _rule_code(rule)
    conditional = _resolve_0603_condition_not_applicable(rule, medical_record_map, doc_text)
    if conditional:
        return conditional
    if code == "3.1.1":
        return _resolve_0603_record_completeness(rule, medical_record_map, doc_text)
    if code == "1.2.2":
        return _resolve_0603_death_discharge_instruction_na(rule, medical_record_map)
    if code == "1.2.3":
        return _resolve_0603_death_discharge_instruction_na(rule, medical_record_map) or _resolve_0603_discharge_followup_instruction(rule, doc_text)
    if code == "1.10.3":
        return _resolve_0603_consultation_recorded_in_progress(rule, medical_record_map, doc_text)
    if code == "2.1.2":
        return _resolve_0603_first_course_traceability(rule, medical_record_map, doc_text)
    if code == "2.2.2":
        return _resolve_0603_progress_interval(rule, medical_record_map, doc_text)
    if code == "2.5.2":
        return _resolve_0603_rescue_record_timeliness(rule, medical_record_map, doc_text)
    if code in {"1.11.2", "1.11.3"}:
        return _resolve_0603_conditional_na(rule, medical_record_map)
    if code == "3.2.1":
        return _resolve_0603_progress_timeliness(rule, medical_record_map, doc_text)
    if code == "3.2.2":
        return _resolve_0603_progress_similarity(rule, medical_record_map, doc_text)
    if code == "3.3.1":
        return _resolve_0603_cover_sheet_fields(rule, medical_record_map, doc_text)
    if code == "3.3.2":
        return _resolve_0603_diagnosis_consistency(rule, medical_record_map, doc_text)
    if code == "3.4.3":
        return _resolve_0603_alternative_plan(rule, medical_record_map, doc_text)
    return None


_GENERIC_MISSING_TARGETS = {
    "诊断",
    "入院诊断",
    "出院诊断",
    "主要诊断",
    "初步诊断",
    "鉴别诊断",
}


def _missing_targets_from_result(item: dict[str, Any]) -> list[str]:
    targets: list[str] = []

    def add(value: Any) -> None:
        text = str(value or "").strip()
        if not text:
            return
        compact = _compact(text)
        if len(compact) < 2 or compact in {_compact(value) for value in _GENERIC_MISSING_TARGETS}:
            return
        if text not in targets:
            targets.append(text)

    for key in ("missing_target", "claimed_absent_term"):
        add(item.get(key))
    for problem in item.get("problem_items") or []:
        if not isinstance(problem, dict):
            continue
        for key in ("missing_target", "claimed_absent_term"):
            add(problem.get(key))
        for key in ("label", "detail"):
            for match in re.finditer(r"[\"'“‘《](?P<target>[^\"'”’》]{2,40})[\"'”’》]", str(problem.get(key) or "")):
                add(match.group("target"))
    for key in ("summary", "reasoning"):
        for match in re.finditer(r"[\"'“‘《](?P<target>[^\"'”’》]{2,40})[\"'”’》]", str(item.get(key) or "")):
            add(match.group("target"))
    return targets


def _looks_like_diagnosis_absence_claim(item: dict[str, Any], rule: dict[str, Any]) -> bool:
    text = " ".join(
        str(value or "")
        for value in (
            rule.get("check_rule"),
            rule.get("rule_requirement"),
            rule.get("rule_name"),
            item.get("summary"),
            item.get("reasoning"),
            item.get("missing_target"),
            item.get("claimed_absent_term"),
        )
    )
    for problem in item.get("problem_items") or []:
        if isinstance(problem, dict):
            text += " " + " ".join(str(problem.get(key) or "") for key in ("label", "detail", "missing_target", "claimed_absent_term"))
    return any(token in text for token in ("漏诊", "误诊", "诊断不", "缺少诊断", "未列入诊断", "未记录诊断"))


def _diagnosis_source_doc_ids(medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> list[str]:
    doc_ids: list[str] = []
    for label in ("病案首页", "入院记录", "首次病程记录"):
        for doc in _docs_matching_label(medical_record_map, label):
            doc_id = str(doc.get("doc_id") or "")
            if doc_id and doc_id not in doc_ids:
                doc_ids.append(doc_id)
    for doc_id, text in doc_text.items():
        compact = _compact(text)
        if any(anchor in compact for anchor in ("入院诊断", "初步诊断", "主要诊断", "诊断依据")) and doc_id not in doc_ids:
            doc_ids.append(doc_id)
    return doc_ids


def _diagnosis_source_text(medical_record_map: dict[str, Any], doc_text: dict[str, str]) -> str:
    doc_ids = _diagnosis_source_doc_ids(medical_record_map, doc_text)
    return "\n".join(doc_text.get(doc_id, "") for doc_id in doc_ids if doc_text.get(doc_id)).strip()


def _diagnosis_missing_target_present_ref(
    item: dict[str, Any],
    *,
    rule: dict[str, Any],
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
) -> tuple[str | None, dict[str, Any] | None]:
    if not _looks_like_diagnosis_absence_claim(item, rule):
        return None, None
    doc_ids = _diagnosis_source_doc_ids(medical_record_map, doc_text)
    if not doc_ids:
        return None, None
    for target in _missing_targets_from_result(item):
        compact_target = _compact(target)
        if not compact_target:
            continue
        for doc_id in doc_ids:
            text = doc_text.get(doc_id, "")
            if compact_target not in _compact(text):
                continue
            ref = _validated_text_ref_for_doc(
                doc_id,
                text,
                target,
                medical_record_map=medical_record_map,
                doc_text=doc_text,
            )
            return target, ref
    return None, None


def _diagnosis_missing_target_already_present(
    item: dict[str, Any],
    *,
    rule: dict[str, Any],
    medical_record_map: dict[str, Any],
    doc_text: dict[str, str],
) -> str | None:
    target, _ref = _diagnosis_missing_target_present_ref(
        item,
        rule=rule,
        medical_record_map=medical_record_map,
        doc_text=doc_text,
    )
    return target


_ABSENCE_TARGET_RE = re.compile(
    r"(?:缺少|缺乏|未见|未找到|未记录|未提供|没有|无)"
    r"(?P<target>[\u4e00-\u9fffA-Za-z0-9（）()、/]{2,30})"
)
_TARGET_SUFFIXES = ("相关内容", "内容", "记录", "项目", "信息", "字段", "描述", "要素")
_NEGATIVE_TARGET_PREFIXES = ("未见", "未记录", "未找到", "未提供", "没有", "缺少", "缺乏", "无")


def _claimed_absence_targets_from_text(text: str) -> list[str]:
    targets: list[str] = []
    for match in _ABSENCE_TARGET_RE.finditer(str(text or "")):
        target = match.group("target")
        target = re.split(r"[，。；;、\s]", target, maxsplit=1)[0]
        target = target.strip("：:，。；;、. ")
        if len(_compact(target)) < 2:
            continue
        if target not in targets:
            targets.append(target)
    return targets


def _claimed_absence_targets_from_result(item: dict[str, Any]) -> list[str]:
    targets: list[str] = []

    def add(value: Any) -> None:
        text = str(value or "").strip()
        if text and text not in targets:
            targets.append(text)

    for key in ("missing_target", "claimed_absent_term"):
        add(item.get(key))
    for key in ("summary", "reasoning"):
        for target in _claimed_absence_targets_from_text(str(item.get(key) or "")):
            add(target)
    for problem in item.get("problem_items") or []:
        if not isinstance(problem, dict):
            continue
        for key in ("missing_target", "claimed_absent_term"):
            add(problem.get(key))
        for key in ("label", "detail"):
            for target in _claimed_absence_targets_from_text(str(problem.get(key) or "")):
                add(target)
    return targets


def _target_variants(target: str) -> list[str]:
    compact_target = _compact(target)
    variants = {compact_target} if compact_target else set()
    for suffix in _TARGET_SUFFIXES:
        compact_suffix = _compact(suffix)
        if compact_target.endswith(compact_suffix) and len(compact_target) > len(compact_suffix) + 1:
            variants.add(compact_target[: -len(compact_suffix)])
    return sorted((item for item in variants if item), key=len, reverse=True)


def _quote_negates_target(compact_quote: str, compact_target: str) -> bool:
    if not compact_quote or not compact_target:
        return False
    if any(f"{prefix}{compact_target}" in compact_quote for prefix in _NEGATIVE_TARGET_PREFIXES):
        return True
    return any(
        phrase in compact_quote
        for phrase in (
            f"{compact_target}缺失",
            f"{compact_target}缺如",
            f"{compact_target}未见",
            f"{compact_target}未记录",
            f"{compact_target}未提供",
        )
    )


def _claimed_missing_target_present_in_validated_quote(
    item: dict[str, Any],
    validated_refs: list[dict[str, Any]],
) -> str | None:
    quote_texts = [
        str(ref.get("quote") or "")
        for ref in validated_refs
        if isinstance(ref, dict) and str(ref.get("source_kind") or "document_quote") != "medical_record_map"
    ]
    if not quote_texts:
        return None
    compact_quotes = [_compact(text) for text in quote_texts if _compact(text)]
    if not compact_quotes:
        return None
    for target in _claimed_absence_targets_from_result(item):
        for variant in _target_variants(target):
            for compact_quote in compact_quotes:
                if variant in compact_quote and not _quote_negates_target(compact_quote, variant):
                    return target
    return None


def _issue_only_claims_absence_of_target(item: dict[str, Any], target: str) -> bool:
    problem_items = [problem for problem in item.get("problem_items") or [] if isinstance(problem, dict)]
    if not problem_items:
        return True
    variants = _target_variants(target)
    if not variants:
        return False
    for problem in problem_items:
        text = " ".join(
            str(problem.get(key) or "")
            for key in ("label", "detail", "missing_target", "claimed_absent_term")
        )
        compact_text = _compact(text)
        if not any(variant in compact_text for variant in variants):
            return False
        if not any(token in text for token in ("缺", "漏", "未", "无", "没有", "遗漏")):
            return False
    return True


def _has_stable_document(medical_record_map: dict[str, Any], label: str) -> bool:
    return bool(_docs_matching_label(medical_record_map, label))


def _inventory_item_for_label(medical_record_map: dict[str, Any], label: str) -> dict[str, Any] | None:
    for item in medical_record_map.get("document_inventory") or []:
        if isinstance(item, dict) and str(item.get("label") or "").strip() == label:
            return item
    return None


def _problem_item_label(problem: dict[str, Any], index: int) -> str:
    for key in ("label", "missing_target", "claimed_absent_term", "detail"):
        text = str(problem.get(key) or "").strip()
        if text:
            return text[:80]
    return f"第{index + 1}项问题"


def _invalid_problem_items_text(invalid_problem_items: list[tuple[int, dict[str, Any], list[str]]]) -> str:
    labels = [_problem_item_label(problem, index) for index, problem, _errors in invalid_problem_items]
    return _join_cn(labels) if labels else "未命名问题"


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
    invalid_problem_items: list[tuple[int, dict[str, Any], list[str]]] = []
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
            errors = problem_errors or ["missing_problem_evidence"]
            invalid_problem_items.append((index, problem, errors))
            label = _problem_item_label(problem, index)
            validation_errors.extend(f"problem_{index}:{error}:label={label}" for error in errors)
    landed = top_landed or bool(validated_problem_items)
    existing_missing_target, existing_target_ref = _diagnosis_missing_target_present_ref(
        item,
        rule=rule,
        medical_record_map=medical_record_map,
        doc_text=doc_text,
    )
    if status == "issue" and existing_missing_target:
        validated_problem_items = []
        validation_errors.append(f"claimed_missing_target_present_in_diagnosis_sources:{existing_missing_target}")
        if _issue_only_claims_absence_of_target(item, existing_missing_target) and existing_target_ref:
            status = "pass"
            validated_refs = [existing_target_ref]
            item = {
                **item,
                "summary": f"符合：本项检查诊断是否完整。已在诊断来源文书中找到“{existing_missing_target}”，未发现该诊断漏记。",
                "reasoning": "漏诊/缺诊类结论必须核对所有诊断来源；该诊断已在原文中出现，因此撤销不符合结论并判为符合。",
            }
        else:
            status = "review_needed"
            validated_refs = []
            requirement = _brief_rule_requirement(rule)
            item = {
                **item,
                "summary": (
                    f"需复核：规则要求：{requirement}。"
                    "当前没有足够原文证据支持“不符合”结论，系统不能直接判为不符合，需要人工复核。"
                ),
                "reasoning": "漏诊/缺诊类结论必须核对所有诊断来源；当前证据不足以支持不符合，也不足以安全改判为符合。",
            }
    contradictory_quote_target = _claimed_missing_target_present_in_validated_quote(item, validated_refs)
    if status == "issue" and contradictory_quote_target:
        validated_problem_items = []
        validation_errors.append(f"claimed_missing_target_present_in_validated_quote:{contradictory_quote_target}")
        if _issue_only_claims_absence_of_target(item, contradictory_quote_target):
            status = "pass"
            item = {
                **item,
                "summary": f"符合：本项检查是否记录“{contradictory_quote_target}”。已在原文证据中找到相关内容，未发现该项缺失。",
                "reasoning": "不符合结论必须和引用证据一致；引用证据已经包含被认为缺失的内容，因此撤销不符合结论并判为符合。",
            }
        else:
            status = "review_needed"
            validated_refs = []
            requirement = _brief_rule_requirement(rule)
            item = {
                **item,
                "summary": (
                    f"需复核：规则要求：{requirement}。"
                    "当前没有足够原文证据支持“不符合”结论，系统不能直接判为不符合，需要人工复核。"
                ),
                "reasoning": "不符合结论必须和引用证据一致；当前证据不足以支持不符合，也不足以安全改判为符合。",
            }
    if status in {"issue", "review_needed"} and code == "3.3.2" and not _has_stable_document(medical_record_map, "出院记录"):
        status = "review_needed"
        validated_problem_items = []
        validated_refs = []
        validation_errors.append("stable_discharge_record_required_for_3_3_2_issue")
        discharge_inventory = _inventory_item_for_label(medical_record_map, "出院记录") or {}
        inventory_status = str(discharge_inventory.get("status") or "未识别").strip()
        inventory_reason = str(discharge_inventory.get("reason") or "").strip()
        reason_text = f"出院记录在病历地图中为“{inventory_status}”"
        if inventory_reason:
            reason_text += f"，原因：{inventory_reason.rstrip('。；;')}"
        reason_text += "；地图中没有可引用的正式出院记录文书。"
        item = {
            **item,
            "summary": "需复核：没有稳定识别到正式出院记录文书，不能自动比对病案首页主要诊断与出院记录是否一致。",
            "reasoning": f"3.3.2 的比对对象是病案首页主要诊断和出院记录。{reason_text}因此系统不把病案首页内部字段或其他文书当作正式出院记录来判定一致或不一致。",
        }
    if status == "issue" and problem_items and len(validated_problem_items) < len(problem_items):
        status = "review_needed"
        requirement = _brief_rule_requirement(rule)
        invalid_text = _invalid_problem_items_text(invalid_problem_items)
        item = {
            **item,
            "summary": (
                f"需复核：规则要求：{requirement}。"
                f"模型列出的这些问题没有可落地的原文证据：{invalid_text}。"
                "系统不能把没有证据的问题当成不符合，需要人工复核。"
            ),
            "reasoning": f"不符合结论中的每个具体问题都必须有可验证证据；当前未通过证据校验的问题包括：{invalid_text}。",
        }
    elif status == "issue" and not landed:
        status = "review_needed"
        requirement = _brief_rule_requirement(rule)
        item = {
            **item,
            "summary": (
                f"需复核：规则要求：{requirement}。"
                "本项暂时没有找到能落到当前病历地图或原文摘录的证据。"
                "系统不能把没有可验证证据的问题当成不符合，需要人工复核。"
            ),
            "reasoning": "不符合结论必须有可验证证据；本条证据校验未通过。",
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
        "evidence_refs": validated_refs if status in {"pass", "issue"} else [],
        "confidence": item.get("confidence"),
        "source": "llm_structured_verified" if status in {"pass", "issue"} and validated_refs else "llm_structured",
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


def _raise_if_cancel_requested(conn: Any, state: GraphState) -> None:
    run_id = str(state.get("run_id") or "").strip()
    if not run_id:
        return
    row = fetch_one(conn, "SELECT cancel_requested_at FROM review_runs WHERE run_id = %s", (run_id,))
    if row and str(row.get("cancel_requested_at") or "").strip():
        raise ReviewRunCancelled(run_id)


def _results_by_code(raw_results: list[Any], expected_codes: list[str]) -> dict[str, dict[str, Any]]:
    returned: dict[str, dict[str, Any]] = {}
    loose_items: list[dict[str, Any]] = []
    for item in raw_results or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if code:
            returned[code] = item
        else:
            loose_items.append(item)
    if len(expected_codes) == 1:
        expected = expected_codes[0]
        if expected not in returned and len(returned) == 1:
            only_item = next(iter(returned.values()))
            returned = {expected: {**only_item, "code": expected}}
        elif expected not in returned and len(loose_items) == 1:
            returned[expected] = {**loose_items[0], "code": expected}
    return returned


def run_chart_qc_0603(state: GraphState, conn: Any) -> GraphState:
    run_started = time.monotonic()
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
    doc_text = _doc_text_by_id(medical_record_map, document_sections, parsed_pages=state.get("parsed_pages") or [])
    rule_by_code = {_rule_code(rule): rule for rule in rules if _rule_code(rule)}

    results: list[dict[str, Any]] = []
    llm_rules = []
    fact_layer_result_count = 0
    deterministic_result_count = 0
    for rule in rules:
        if not _rule_code(rule):
            continue
        if _is_default_pass(rule):
            results.append(_default_pass_result(rule))
            continue
        fact_layer_result = _resolve_0603_fact_layer_rule(
            rule,
            medical_record_map=medical_record_map,
            doc_text=doc_text,
        )
        if fact_layer_result:
            results.append(fact_layer_result)
            fact_layer_result_count += 1
            continue
        deterministic_result = _resolve_0603_deterministic_rule(
            rule,
            medical_record_map=medical_record_map,
            doc_text=doc_text,
        )
        if deterministic_result:
            results.append(deterministic_result)
            deterministic_result_count += 1
            continue
        llm_rules.append(rule)

    llm_errors: list[dict[str, Any]] = []
    llm_review_calls = 0
    llm_review_elapsed_ms = 0

    def _llm_context(batch_rules: list[dict[str, Any]]) -> dict[str, Any]:
        expected_codes = [_rule_code(rule) for rule in batch_rules if _rule_code(rule)]
        documents = _document_context(medical_record_map, doc_text=doc_text, rules=batch_rules)
        return {
            "schema_version": CHART_QC_0603_RESULT_SCHEMA_VERSION,
            "runtime_context": {
                "run_id": state.get("run_id"),
                "case_id": state.get("case_id"),
            },
            "expected_result_codes": expected_codes,
            "rules": [_llm_rule_payload(rule) for rule in batch_rules],
            "medical_record_map": _medical_record_map_summary(medical_record_map, documents=documents),
            "documents": documents,
            "policy": {
                "must_return_one_result_per_code": expected_codes,
                "issue_requires_landed_evidence": True,
                "unknown_or_unverified_must_be_review_needed": True,
                "uncertain_map_blocks_missing_issue_not_landed_pass": True,
                "targeted_snippets_are_recall_only": True,
                "name_is_display_only": True,
                "check_rule_is_executable_requirement": True,
            },
        }

    def _call_llm_batch(batch_rules: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
        nonlocal llm_review_calls, llm_review_elapsed_ms
        started = time.monotonic()
        raw, meta = get_llm_client().call_structured(
            task_name="chart_qc_0603_review",
            context=_llm_context(batch_rules),
            output_model=ChartQc0603ReviewResult,
            deterministic=True,
        )
        llm_review_calls += 1
        llm_review_elapsed_ms += int((time.monotonic() - started) * 1000)
        returned = _results_by_code(raw.get("results") or [], [_rule_code(rule) for rule in batch_rules if _rule_code(rule)])
        return returned, meta

    def _append_normalized_result(rule: dict[str, Any], item: dict[str, Any], meta: dict[str, Any]) -> None:
        normalized = _normalize_llm_result(
            item,
            rule_by_code=rule_by_code,
            medical_record_map=medical_record_map,
            doc_text=doc_text,
        )
        normalized["llm_meta"] = {
            "elapsed_ms": meta.get("elapsed_ms"),
            "model": meta.get("model") or meta.get("model_name"),
            "llm_mode": meta.get("llm_mode"),
            "validation_error": meta.get("validation_error"),
            "remote_error": meta.get("remote_error"),
        }
        results.append(normalized)

    for batch in _chunks(llm_rules, MAX_RULES_PER_LLM_CALL):
        try:
            _raise_if_cancel_requested(conn, state)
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
                    _raise_if_cancel_requested(conn, state)
                    retry_returned, retry_meta = _call_llm_batch(missing_rules)
                    for rule in missing_rules:
                        code = _rule_code(rule)
                        retry_item = retry_returned.get(code)
                        if retry_item:
                            _append_normalized_result(rule, retry_item, retry_meta)
                        else:
                            results.append(_review_needed_missing_result(rule, "需复核：自动质控暂未形成本检查点的结构化结果。"))
                except Exception as exc:  # noqa: BLE001
                    llm_errors.append({"message": str(exc), "rule_codes": [_rule_code(rule) for rule in missing_rules], "retry": "missing_batch"})
                    for rule in missing_rules:
                        results.append(_review_needed_missing_result(rule, "需复核：自动质控暂未完成本检查点判断。"))
        except Exception as exc:  # noqa: BLE001
            llm_errors.append({"message": str(exc), "rule_codes": [_rule_code(rule) for rule in batch]})
            for rule in batch:
                results.append(_review_needed_missing_result(rule, "需复核：自动质控暂未完成本检查点判断。"))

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
    state_map_stats = state.get("chart_qc_0603_map_generation_stats") if isinstance(state.get("chart_qc_0603_map_generation_stats"), dict) else {}
    embedded_map_stats = medical_record_map.get("generation_stats") if isinstance(medical_record_map.get("generation_stats"), dict) else {}
    map_stats = state_map_stats or embedded_map_stats
    performance = {
        "map_source": (medical_record_map.get("source") or map_stats.get("source") or "unknown"),
        "map_generation_ms": map_stats.get("elapsed_ms"),
        "map_llm_calls": int(map_stats.get("llm_calls") or 0),
        "fact_extractor_llm_calls": int(map_stats.get("fact_extractor_llm_calls") or 0),
        "fact_extractor_elapsed_ms": map_stats.get("fact_extractor_elapsed_ms"),
        "review_llm_calls": llm_review_calls,
        "review_llm_elapsed_ms": llm_review_elapsed_ms,
        "total_runner_ms": int((time.monotonic() - run_started) * 1000),
        "fact_layer_result_count": fact_layer_result_count,
        "deterministic_result_count": deterministic_result_count,
        "llm_rule_count": len(llm_rules),
    }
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
        "performance": performance,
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
