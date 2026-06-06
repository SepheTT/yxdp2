from __future__ import annotations

import html
import re
import time
import unicodedata
from difflib import SequenceMatcher
from typing import Any

from app.core.database import dumps_json, execute, fetch_one, loads_json, utc_now_iso
from app.llm.structured_output import ChartQc0603MapBuilderResult


CHART_QC_0603_CONTRACT_ID = "chart_qc_0603_v1"
CHART_QC_0603_RESULT_SCHEMA_VERSION = "chart_qc_0603_v1"
CHART_QC_0603_REVIEW_TYPE = "chart_qc_case_review"

MAP_STATUSES = {"building", "ready", "failed"}

CORE_REQUIRED_DOC_LABELS = {"病案首页", "入院记录", "出院记录"}
PAGE_TITLE_REGION_LINE_LIMIT = 4
NORMALIZED_TITLE_REGION_LINE_LIMIT = 16
NORMALIZATION_DEBUG_HEAD_LINE_LIMIT = 20
NORMALIZATION_DEBUG_HINT_LIMIT = 120
MAX_CANDIDATE_SUPPLEMENT_PAGES = 2
COVER_SHEET_PAGE1_ANCHORS = (
    "住院号",
    "入院时间",
    "出院时间",
    "实际住院",
    "住院天数",
    "门(急)诊诊断",
    "门急诊诊断",
    "主要诊断",
    "入院科别",
    "出院科别",
)

FACT_EXTRACTOR_DOC_LIMITS: dict[str, int] = {
    "病案首页": 1,
    "入院记录": 2,
    "首次病程记录": 2,
    "上级医师查房记录": 2,
    "出院记录": 2,
    "会诊记录": 4,
    "死亡记录": 1,
    "死亡病例讨论记录": 1,
    "授权委托书": 2,
    "知情同意书": 4,
}

FACT_EXTRACTOR_ALLOWED_LABELS = set(FACT_EXTRACTOR_DOC_LIMITS)

CANDIDATE_FACT_ALLOWED_DOC_LABELS: dict[str, tuple[str, ...]] = {
    "cover_sheet_admission_time": ("病案首页",),
    "cover_sheet_discharge_time": ("病案首页",),
    "cover_sheet_actual_stay_days": ("病案首页",),
    "cover_sheet_primary_diagnosis": ("病案首页",),
    "consultation_request_time": ("会诊记录",),
    "consultation_arrival_time": ("会诊记录",),
    "consultation_opinion_time": ("会诊记录",),
    "death_time": ("死亡记录",),
    "death_discussion_time": ("死亡病例讨论记录",),
    "discharge_followup_instruction_present": ("出院记录",),
    "first_progress_differential_diagnosis_present": ("首次病程记录",),
}

CANDIDATE_FACT_ALLOWED_DOC_PREFIXES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("admission_record_", ("入院记录",)),
    ("admission_physical_", ("入院记录",)),
    ("first_superior_round_", ("上级医师查房记录", "首次病程记录", "日常病程记录", "病程记录")),
)

DOCUMENT_TITLE_ALIASES: dict[str, list[str]] = {
    "病案首页": ["病案首页", "病历首页", "住院病案首页", "出院病案首页"],
    "入院记录": ["入院记录", "住院记录", "入院病历"],
    "出院记录": ["出院记录", "出院小结", "出院摘要"],
    "首次病程记录": ["首次病程记录", "首次病程"],
    "日常病程记录": ["日常病程记录", "病程记录", "病程录"],
    "上级医师查房记录": ["上级医师查房记录", "主任医师查房记录", "副主任医师查房记录", "主治医师查房记录"],
    "手术记录": ["手术记录"],
    "有创诊疗操作记录": ["有创诊疗操作记录", "穿刺记录", "置管记录", "胸腔穿刺记录", "腹腔穿刺记录", "腰椎穿刺记录", "骨髓穿刺记录"],
    "麻醉记录": ["麻醉记录"],
    "知情同意书": ["知情同意书"],
    "授权委托书": ["授权委托书", "患者授权委托书", "法定监护人授权委托书"],
    "会诊记录": ["会诊记录", "会诊单"],
    "死亡记录": ["死亡记录"],
    "死亡病例讨论记录": ["死亡病例讨论", "死亡病例讨论记录", "死亡病例讨论结论记录"],
    "体温单": ["体温单"],
    "医嘱单": ["医嘱单", "长期医嘱单", "临时医嘱单"],
}

LABEL_ALIASES: dict[str, list[str]] = {
    "病案首页": [
        "病案首页",
        "住院病案首页",
        "出院病案首页",
        "首页",
        "住院号",
        "入院时间",
        "出院时间",
        "实际住院",
        "入院科别",
        "出院科别",
        "病区",
        "出院诊断",
    ],
    "入院记录": ["入院记录", "住院记录", "入院病历", "主诉", "现病史", "既往史", "体格检查"],
    "出院记录": ["出院记录", "出院小结", "出院诊断", "出院医嘱", "出院情况"],
    "首次病程记录": ["首次病程记录", "首次病程", "病例特点", "鉴别诊断"],
    "日常病程记录": ["日常病程记录", "病程记录"],
    "手术记录": ["手术记录", "手术日期", "手术名称"],
    "麻醉记录": ["麻醉记录", "麻醉方法"],
    "知情同意书": ["知情同意书", "患者签字", "家属签字"],
    "授权委托书": ["授权委托书", "被授权人", "委托人", "授权人签字"],
    "会诊记录": ["会诊记录", "会诊申请", "会诊意见"],
    "死亡记录": ["死亡记录", "死亡时间", "死亡原因"],
    "死亡病例讨论记录": ["死亡病例讨论", "死亡病例讨论记录"],
    "体温单": ["体温单", "体温", "脉搏", "呼吸", "血压"],
    "医嘱单": ["医嘱单", "长期医嘱", "临时医嘱"],
}


def _norm_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip()


def _contains_any(text: str, needles: list[str]) -> bool:
    compact = _norm_text(text)
    return any(_norm_text(needle) and _norm_text(needle) in compact for needle in needles)


def _dedupe_texts(values: list[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        key = _norm_text(text)
        if not text or not key or key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _normalize_status(value: Any) -> str:
    status = str(value or "building").strip().lower()
    return status if status in MAP_STATUSES else "building"


def load_current_medical_record_map(conn: Any, *, case_id: str) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT case_id, status, map_json, warnings_json, source_run_id,
               error_text, updated_by_user_id, created_at, updated_at
          FROM case_medical_record_maps
         WHERE case_id = %s
        """,
        (case_id,),
    )
    if not row:
        return None
    map_payload = loads_json(row.get("map_json"), {})
    warnings = loads_json(row.get("warnings_json"), [])
    if not isinstance(map_payload, dict):
        map_payload = {}
    if not isinstance(warnings, list):
        warnings = []
    return {
        "case_id": row.get("case_id"),
        "status": _normalize_status(row.get("status")),
        "map_json": map_payload,
        "warnings": warnings,
        "source_run_id": row.get("source_run_id"),
        "error_text": row.get("error_text"),
        "updated_by_user_id": row.get("updated_by_user_id"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def persist_current_medical_record_map(
    conn: Any,
    *,
    case_id: str,
    status: str,
    map_json: dict[str, Any] | None = None,
    warnings: list[dict[str, Any]] | None = None,
    source_run_id: str | None = None,
    updated_by_user_id: str | None = None,
    error_text: str | None = None,
) -> None:
    normalized_status = _normalize_status(status)
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO case_medical_record_maps(
          case_id, status, map_json, warnings_json, source_run_id, error_text,
          updated_by_user_id, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (case_id) DO UPDATE SET
          status = EXCLUDED.status,
          map_json = EXCLUDED.map_json,
          warnings_json = EXCLUDED.warnings_json,
          source_run_id = EXCLUDED.source_run_id,
          error_text = EXCLUDED.error_text,
          updated_by_user_id = EXCLUDED.updated_by_user_id,
          updated_at = EXCLUDED.updated_at
        """,
        (
            case_id,
            normalized_status,
            dumps_json(map_json or {}),
            dumps_json(warnings or []),
            source_run_id,
            str(error_text or "").strip()[:2000] or None,
            updated_by_user_id,
            now,
            now,
        ),
    )


def _schema_section_defs(section_schema: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(section_schema, dict):
        return []
    result: list[dict[str, Any]] = []
    for item in section_schema.get("sections") or []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("section_type") or item.get("checklist_category") or "").strip()
        if not label:
            continue
        result.append(
            {
                "label": label,
                "required": bool(item.get("is_required")) or label in CORE_REQUIRED_DOC_LABELS,
                "roles": [str(role) for role in (item.get("semantic_roles") or []) if str(role).strip()],
                "keywords": [str(k) for k in (item.get("keywords") or []) if str(k).strip()],
            }
        )
    return result


def _role_index(section_schema: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    by_type: dict[str, dict[str, Any]] = {}
    for item in _schema_section_defs(section_schema):
        by_type[item["label"]] = item
    return by_type


def _page_range(pages: list[Any]) -> dict[str, int | None]:
    page_numbers: list[int] = []
    for page in pages:
        try:
            page_numbers.append(int(page))
        except (TypeError, ValueError):
            continue
    if not page_numbers:
        return {"start": None, "end": None}
    return {"start": min(page_numbers), "end": max(page_numbers)}


def _compact_preview(text: str, limit: int = 600) -> str:
    normalized = "\n".join(line.strip() for line in str(text or "").splitlines() if line.strip())
    if len(normalized) <= limit:
        return normalized
    return normalized[:limit].rstrip() + "..."


def _normalize_quote_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[\s\u3000]+", "", text)
    return text.strip()


def quote_lands_in_text(quote: str, text: str) -> bool:
    compact_quote = _normalize_quote_text(quote)
    if not compact_quote:
        return False
    compact_text = _normalize_quote_text(text)
    if compact_quote in compact_text:
        return True
    if len(compact_quote) < 10 or not compact_text:
        return False
    probe = compact_quote[:240]
    window_size = min(len(compact_text), max(len(probe) + 32, int(len(probe) * 1.35)))
    step = max(8, len(probe) // 4)
    for start in range(0, max(1, len(compact_text) - window_size + 1), step):
        window = compact_text[start:start + window_size]
        if SequenceMatcher(None, probe, window).ratio() >= 0.86:
            return True
    return False


def _ocr_html_to_plain_line(value: Any) -> str:
    text = unicodedata.normalize("NFKC", html.unescape(str(value or "")))
    text = re.sub(r"</(?:tr|p|div|h[1-6])\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(?:td|th)\s*>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n+", "\n", text)
    return text.strip()


def _ocr_html_to_title_line(value: Any) -> str:
    text = _ocr_html_to_plain_line(value)
    if not text:
        return ""
    compact = _norm_text(text)
    if compact in {"div", "table", "thead", "tbody", "tr", "td", "th"}:
        return ""
    return text


def build_ocr_line_index(parsed_pages: list[dict[str, Any]] | None) -> dict[str, Any]:
    lines: list[dict[str, Any]] = []
    page_text: dict[int, str] = {}
    title_ranks: dict[int, int] = {}
    for page_index, page in enumerate(parsed_pages or [], start=1):
        if not isinstance(page, dict):
            continue
        try:
            page_no = int(page.get("global_page_no") or page.get("page_no") or page_index)
        except (TypeError, ValueError):
            page_no = page_index
        raw_text = str(page.get("text") or "")
        if raw_text.strip():
            page_text[page_no] = raw_text
        line_no = 0
        for raw_line in raw_text.splitlines():
            text = str(raw_line or "").strip()
            if not text:
                continue
            line_no += 1
            title_text = _ocr_html_to_title_line(text)
            plain_text = _ocr_html_to_plain_line(text)
            title_rank = None
            if title_text:
                title_ranks[page_no] = title_ranks.get(page_no, 0) + 1
                title_rank = title_ranks[page_no]
            lines.append(
                {
                    "line_id": f"P{page_no:02d}-L{line_no:03d}",
                    "page": page_no,
                    "line": line_no,
                    "text": text,
                    "title_text": title_text,
                    "plain_text": plain_text,
                    "title_rank": title_rank,
                }
            )
    return {
        "lines": lines,
        "page_text": page_text,
        "rendered_text": "\n".join(f"{item['line_id']} {item['text']}" for item in lines),
        "total_pages": len(page_text),
        "total_lines": len(lines),
        "total_chars": sum(len(str(item.get("text") or "")) for item in lines),
    }


def text_from_ocr_range(
    line_index: dict[str, Any],
    *,
    start_page: Any,
    start_line: Any,
    end_page: Any,
    end_line: Any,
) -> str:
    try:
        sp = int(start_page)
        sl = int(start_line)
        ep = int(end_page)
        el = int(end_line)
    except (TypeError, ValueError):
        return ""
    if ep < sp or (ep == sp and el < sl):
        return ""
    parts: list[str] = []
    for item in line_index.get("lines") or []:
        if not isinstance(item, dict):
            continue
        page = int(item.get("page") or 0)
        line = int(item.get("line") or 0)
        if (page > sp or (page == sp and line >= sl)) and (page < ep or (page == ep and line <= el)):
            parts.append(str(item.get("text") or ""))
    return "\n".join(parts).strip()


def _line_items_from_ocr_range(
    line_index: dict[str, Any],
    *,
    start_page: Any,
    start_line: Any,
    end_page: Any,
    end_line: Any,
) -> list[dict[str, Any]]:
    try:
        sp = int(start_page)
        sl = int(start_line)
        ep = int(end_page)
        el = int(end_line)
    except (TypeError, ValueError):
        return []
    if ep < sp or (ep == sp and el < sl):
        return []
    result: list[dict[str, Any]] = []
    for item in line_index.get("lines") or []:
        if not isinstance(item, dict):
            continue
        page = int(item.get("page") or 0)
        line = int(item.get("line") or 0)
        if (page > sp or (page == sp and line >= sl)) and (page < ep or (page == ep and line <= el)):
            result.append(item)
    return result


def _doc_text_with_line_ids(
    doc: dict[str, Any],
    line_index: dict[str, Any],
    *,
    max_chars: int = 5200,
) -> str:
    lines: list[dict[str, Any]] = []
    for source_range in doc.get("source_ranges") or []:
        if not isinstance(source_range, dict):
            continue
        lines.extend(
            _line_items_from_ocr_range(
                line_index,
                start_page=source_range.get("start_page"),
                start_line=source_range.get("start_line"),
                end_page=source_range.get("end_page"),
                end_line=source_range.get("end_line"),
            )
        )
    rendered = "\n".join(f"{item.get('line_id')} {item.get('text')}" for item in lines if item.get("text"))
    if len(rendered) <= max_chars:
        return rendered
    head = rendered[: int(max_chars * 0.68)].rstrip()
    tail = rendered[-int(max_chars * 0.27):].lstrip()
    return f"{head}\n...[中间长文书已省略，事实抽取只可引用可见原文]...\n{tail}"


def _line_windows(lines: list[dict[str, Any]], *, max_lines: int = 220, overlap: int = 18) -> list[list[dict[str, Any]]]:
    if not lines:
        return []
    if len(lines) <= max_lines:
        return [lines]
    windows: list[list[dict[str, Any]]] = []
    step = max(1, max_lines - overlap)
    for start in range(0, len(lines), step):
        window = lines[start:start + max_lines]
        if window:
            windows.append(window)
        if start + max_lines >= len(lines):
            break
    return windows


def _looks_like_title_line(line: str, title: str) -> bool:
    compact = _norm_text(re.sub(r"<[^>]+>", " ", line).replace("#", " "))
    title_compact = _norm_text(title)
    if not compact or not title_compact:
        return False
    if compact == title_compact:
        return True
    if compact.endswith(title_compact) and len(compact) <= len(title_compact) + 18:
        return True
    return bool(re.fullmatch(rf"第\d+次{re.escape(title_compact)}", compact))


def _effective_section_type(section_type: str, text: str) -> tuple[str, str | None]:
    if section_type in {"日常病程记录", "病程记录"}:
        for line in str(text or "")[:700].splitlines()[:8]:
            if _looks_like_title_line(line, "首次病程记录") or _looks_like_title_line(line, "首次病程"):
                return "首次病程记录", section_type
    return section_type, None


def _source_section_index(section: dict[str, Any], fallback_index: int) -> int:
    try:
        value = section.get("index")
        if value is not None:
            return int(value)
    except (TypeError, ValueError):
        pass
    return fallback_index


def build_medical_record_map_from_sections(
    *,
    case_id: str,
    case_version: int,
    run_id: str,
    section_schema_hash: str,
    section_schema: dict[str, Any] | None,
    document_sections: dict[str, Any],
    source: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    section_files = list(document_sections.get("section_files") or [])
    scan_summary = document_sections.get("scan_summary") or {}
    role_defs = _role_index(section_schema)

    warnings: list[dict[str, Any]] = []
    if not section_files:
        warnings.append(
            {
                "code": "no_document_sections",
                "message": "文书切分未产出可用文书，0603 将尽量转为需人工复核。",
            }
        )
    if int(scan_summary.get("total_chars") or 0) <= 0:
        warnings.append(
            {
                "code": "empty_section_text",
                "message": "文书切分文本为空，0603 将尽量转为需人工复核。",
            }
        )

    docs: list[dict[str, Any]] = []
    combined_text_parts: list[str] = []
    for index, section in enumerate(section_files):
        raw_section_type = str(section.get("section_type") or section.get("instance_name") or "").strip()
        text = str(section.get("text") or "")
        section_type, original_section_type = _effective_section_type(raw_section_type, text)
        definition = role_defs.get(section_type) or {}
        combined_text_parts.append(text)
        classification_reason = "文书切分命中标题" if section_type else "文书切分未识别标题"
        if original_section_type:
            classification_reason = f"0603 地图按页首强标题从“{original_section_type}”纠正为“{section_type}”。"
        doc = {
            "doc_id": f"doc_{index + 1:04d}",
            "source_section_index": _source_section_index(section, index),
            "section_type": section_type,
            "display_name": section_type or f"文书 {index + 1}",
            "semantic_roles": definition.get("roles") or [],
            "pages": list(section.get("pages") or []),
            "page_range": _page_range(list(section.get("pages") or [])),
            "char_count": int(section.get("char_count") or len(text)),
            "text_preview": _compact_preview(text),
            "classification": {
                "status": "present",
                "confidence_level": "high" if section_type else "low",
                "reason": classification_reason,
                "original_section_type": original_section_type,
            },
        }
        docs.append(doc)

    all_text = "\n".join(combined_text_parts)
    title_signal_text = _section_title_signal_text(section_files)
    inventory: list[dict[str, Any]] = []
    for definition in _schema_section_defs(section_schema):
        label = definition["label"]
        present_docs = [
            doc
            for doc in docs
            if doc.get("section_type") == label
            or bool(set(doc.get("semantic_roles") or []) & set(definition.get("roles") or []))
        ]
        if present_docs:
            inventory.append(
                {
                    "label": label,
                    "status": "present",
                    "required": bool(definition.get("required")),
                    "confidence_level": "high",
                    "doc_ids": [doc["doc_id"] for doc in present_docs],
                    "reason": "文书地图中已识别到该类文书。",
                }
            )
            continue

        suspected = _contains_any(title_signal_text, _document_title_keywords(label, definition.get("keywords") or []))
        if suspected:
            status = "uncertain"
            confidence = "low"
            reason = "页首标题区出现疑似该文书的标题信号，但文书地图未稳定命中。"
        elif label in CORE_REQUIRED_DOC_LABELS and not warnings:
            status = "absent"
            confidence = "high"
            reason = "核心必需文书未被识别，且未发现解析告警或页首标题信号。"
        else:
            status = "uncertain" if definition.get("required") else "absent"
            confidence = "low" if definition.get("required") else "medium"
            reason = "当前地图未识别该类文书；非核心缺失或识别信号不足，不自动作为明确缺陷。"
        inventory.append(
            {
                "label": label,
                "status": status,
                "required": bool(definition.get("required")),
                "confidence_level": confidence,
                "doc_ids": [],
                "reason": reason,
            }
        )

    counts = {
        "documents": len(docs),
        "inventory_present": sum(1 for item in inventory if item.get("status") == "present"),
        "inventory_absent": sum(1 for item in inventory if item.get("status") == "absent"),
        "inventory_uncertain": sum(1 for item in inventory if item.get("status") == "uncertain"),
    }
    medical_record_map = {
        "schema_version": "chart_qc_0603_medical_record_map_v1",
        "case_id": case_id,
        "case_version": int(case_version or 1),
        "source_run_id": run_id,
        "source": source,
        "section_schema_hash": section_schema_hash,
        "contract_id": CHART_QC_0603_CONTRACT_ID,
        "generated_at": utc_now_iso(),
        "counts": counts,
        "documents": docs,
        "document_inventory": inventory,
        "possible_case_features": derive_possible_case_features(all_text, docs),
        "scan_summary": {
            "sections_found": int(scan_summary.get("sections_found") or counts["documents"]),
            "total_chars": int(scan_summary.get("total_chars") or len(all_text)),
            "total_pages": int(scan_summary.get("total_pages") or 0),
            "classifier_backend_used": document_sections.get("classifier_backend_used"),
        },
    }
    return medical_record_map, warnings


def _allowed_document_types(section_schema: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [
        {
            "label": item["label"],
            "required": item["required"],
            "keywords": item["keywords"],
            "roles": item["roles"],
        }
        for item in _schema_section_defs(section_schema)
    ]


def _window_text(window: list[dict[str, Any]]) -> str:
    return "\n".join(f"{item['line_id']} {item['text']}" for item in window)


def _is_page_title_region(line_no: Any) -> bool:
    try:
        return 1 <= int(line_no) <= PAGE_TITLE_REGION_LINE_LIMIT
    except (TypeError, ValueError):
        return False


def _is_normalized_title_region(title_rank: Any) -> bool:
    try:
        return 1 <= int(title_rank) <= NORMALIZED_TITLE_REGION_LINE_LIMIT
    except (TypeError, ValueError):
        return False


def _page_title_signal_text(lines: list[dict[str, Any]]) -> str:
    return "\n".join(
        str(item.get("title_text") or item.get("plain_text") or item.get("text") or "")
        for item in lines
        if isinstance(item, dict)
        and (_is_normalized_title_region(item.get("title_rank")) or _is_page_title_region(item.get("line")))
    )


def _section_title_signal_text(section_files: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for section in section_files:
        if not isinstance(section, dict):
            continue
        non_empty = [line.strip() for line in str(section.get("text") or "").splitlines() if line.strip()]
        parts.extend(non_empty[:PAGE_TITLE_REGION_LINE_LIMIT])
    return "\n".join(parts)


def _document_title_keywords(label: str, keywords: list[Any] | None = None) -> list[str]:
    title_aliases = DOCUMENT_TITLE_ALIASES.get(label)
    if title_aliases:
        values = _dedupe_texts(title_aliases)
    else:
        values = _dedupe_texts([label, *(keywords or [])])
    return sorted(values, key=lambda item: len(_norm_text(item)), reverse=True)


_BODY_MENTION_PREFIXES = (
    "现病史",
    "既往史",
    "个人史",
    "家族史",
    "诊疗计划",
    "病程中",
    "记录中",
    "详见",
    "提示",
)


def _prefix_is_title_intro(prefix: str) -> bool:
    compact = _norm_text(re.sub(r"<[^>]+>", " ", str(prefix or "")).replace("#", " "))
    if not compact:
        return True
    if "：" in compact or ":" in compact:
        return False
    if re.fullmatch(r"(?:[一二三四五六七八九十百千万\d]+[.、．]?)", compact):
        return True
    if re.fullmatch(r"第[一二三四五六七八九十百千万\d]+次", compact):
        return True
    if re.fullmatch(r"(?:[一二三四五六七八九十百千万\d]+[.、．]?)?第[一二三四五六七八九十百千万\d]+次", compact):
        return True
    if re.search(r"(医院|院区|卫生院|中医院|人民医院|中心医院|省|市|县|区)$", compact) and len(compact) <= 40:
        return True
    return False


def _candidate_strength(
    line_text: str,
    keyword: str,
    *,
    line_no: int,
    title_rank: Any = None,
    title_text: str | None = None,
) -> tuple[str, str]:
    in_title_region = _is_normalized_title_region(title_rank) or _is_page_title_region(line_no)
    if not in_title_region:
        return "none", "不在页首标题区"
    candidate_text = str(title_text or line_text or "")
    compact_line = _norm_text(re.sub(r"<[^>]+>", " ", candidate_text).replace("#", " "))
    compact_keyword = _norm_text(keyword)
    if not compact_line or not compact_keyword or compact_keyword not in compact_line:
        return "none", "未命中关键词"
    keyword_pos = compact_line.find(compact_keyword)
    prefix = compact_line[:keyword_pos]
    heading_marked = str(candidate_text or "").lstrip().startswith("#") or str(line_text or "").lstrip().startswith("#")
    heading_subject_prefix = heading_marked and prefix and ("：" not in prefix and ":" not in prefix) and len(prefix) <= 120
    if prefix and not (_prefix_is_title_intro(prefix) or heading_subject_prefix):
        return "weak", "关键词前存在正文内容，不作为文书标题"
    if prefix and any(prefix.endswith(_norm_text(marker)) or _norm_text(marker) in prefix[-12:] for marker in _BODY_MENTION_PREFIXES):
        return "weak", "关键词前存在正文语境，可能只是正文提及"
    if heading_subject_prefix:
        return "strong", "标题行命中文书标题，关键词前为标题主题"
    if keyword_pos <= 8:
        if in_title_region:
            return "strong", "页首标题区命中文书标题"
        if len(compact_line) <= len(compact_keyword) + 28:
            return "strong", "短标题行命中文书标题"
        return "medium", "行首命中文书标题，行尾可能带元数据或正文"
    if _prefix_is_title_intro(prefix):
        return "strong", "页首标题区命中文书标题"
    if len(compact_line) <= len(compact_keyword) + 18:
        return "medium", "短行内命中文书标题"
    return "weak", "长行中命中文书关键词"


def _candidate_document_hints(
    window: list[dict[str, Any]],
    allowed_types: list[dict[str, Any]],
    *,
    limit: int = 80,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[int, int, str]] = set()
    for item in window:
        if not isinstance(item, dict):
            continue
        line_text = str(item.get("text") or "")
        title_text = str(item.get("title_text") or "")
        plain_text = str(item.get("plain_text") or "")
        title_rank = item.get("title_rank")
        try:
            page_no = int(item.get("page") or 0)
            line_no = int(item.get("line") or 0)
        except (TypeError, ValueError):
            page_no = 0
            line_no = 0
        for doc_def in allowed_types:
            label = str(doc_def.get("label") or "").strip()
            keywords = _document_title_keywords(label, doc_def.get("keywords") or [])
            for keyword in keywords:
                keyword_text = str(keyword or "").strip()
                if not keyword_text:
                    continue
                strength, reason = _candidate_strength(
                    line_text,
                    keyword_text,
                    line_no=line_no,
                    title_rank=title_rank,
                    title_text=title_text,
                )
                if strength == "none":
                    continue
                identity = (page_no, line_no, label)
                if identity in seen:
                    continue
                seen.add(identity)
                candidates.append(
                    {
                        "line_id": item.get("line_id"),
                        "page": page_no,
                        "line": line_no,
                        "doc_type": label,
                        "matched_keyword": keyword_text,
                        "line_text": line_text[:260],
                        "plain_text": plain_text[:260],
                        "title_text": title_text[:260],
                        "title_rank": title_rank,
                        "strength": strength,
                        "reason": reason,
                    }
                )
                break
    strength_order = {"strong": 0, "medium": 1, "weak": 2}
    candidates.sort(key=lambda row: (strength_order.get(str(row.get("strength")), 9), int(row.get("page") or 0), int(row.get("line") or 0)))
    return candidates[:limit]


def _build_normalization_debug(line_index: dict[str, Any], candidate_hints: list[dict[str, Any]]) -> dict[str, Any]:
    pages: dict[int, dict[str, Any]] = {}
    for item in line_index.get("lines") or []:
        if not isinstance(item, dict):
            continue
        page_no = _safe_int(item.get("page"))
        if page_no is None:
            continue
        page = pages.setdefault(
            page_no,
            {
                "page": page_no,
                "raw_head_lines": [],
                "title_lines": [],
            },
        )
        line_entry = {
            "line_id": item.get("line_id"),
            "line": item.get("line"),
            "raw_text": str(item.get("text") or "")[:320],
            "plain_text": str(item.get("plain_text") or "")[:320],
            "title_text": str(item.get("title_text") or "")[:320],
            "title_rank": item.get("title_rank"),
        }
        if len(page["raw_head_lines"]) < NORMALIZATION_DEBUG_HEAD_LINE_LIMIT:
            page["raw_head_lines"].append(line_entry)
        if _is_normalized_title_region(item.get("title_rank")) and len(page["title_lines"]) < NORMALIZATION_DEBUG_HEAD_LINE_LIMIT:
            page["title_lines"].append(line_entry)

    strength_order = {"strong": 0, "medium": 1, "weak": 2}
    ordered_hints = sorted(
        [item for item in candidate_hints if isinstance(item, dict)],
        key=lambda row: (
            strength_order.get(str(row.get("strength")), 9),
            int(row.get("page") or 0),
            int(row.get("line") or 0),
            str(row.get("doc_type") or ""),
        ),
    )
    candidate_preview = ordered_hints[:NORMALIZATION_DEBUG_HINT_LIMIT]
    weak_preview = [
        item
        for item in ordered_hints
        if str(item.get("strength") or "") == "weak"
    ][:NORMALIZATION_DEBUG_HINT_LIMIT]
    return {
        "schema_version": "chart_qc_0603_normalization_debug_v1",
        "source": "ocr_line_normalization",
        "head_line_limit": NORMALIZATION_DEBUG_HEAD_LINE_LIMIT,
        "title_region_line_limit": NORMALIZED_TITLE_REGION_LINE_LIMIT,
        "raw_page_title_region_line_limit": PAGE_TITLE_REGION_LINE_LIMIT,
        "pages": [pages[key] for key in sorted(pages)],
        "candidate_hints": candidate_preview,
        "weak_or_rejected_hints": weak_preview,
        "counts": {
            "pages": len(pages),
            "candidate_hints": len(ordered_hints),
            "strong_hints": sum(1 for item in ordered_hints if str(item.get("strength") or "") == "strong"),
            "medium_hints": sum(1 for item in ordered_hints if str(item.get("strength") or "") == "medium"),
            "weak_hints": sum(1 for item in ordered_hints if str(item.get("strength") or "") == "weak"),
        },
    }


def _line_position_index(line_index: dict[str, Any]) -> dict[tuple[int, int], int]:
    positions: dict[tuple[int, int], int] = {}
    for idx, item in enumerate(line_index.get("lines") or []):
        try:
            positions[(int(item.get("page") or 0), int(item.get("line") or 0))] = idx
        except (TypeError, ValueError):
            continue
    return positions


def _line_at_position(line_index: dict[str, Any], position: int) -> dict[str, Any] | None:
    lines = [item for item in line_index.get("lines") or [] if isinstance(item, dict)]
    if not lines:
        return None
    index = min(max(0, position), len(lines) - 1)
    return lines[index]


def _first_position_after_page(line_index: dict[str, Any], page_no: int) -> int | None:
    for idx, item in enumerate(line_index.get("lines") or []):
        if not isinstance(item, dict):
            continue
        page = _safe_int(item.get("page"))
        if page is not None and page > page_no:
            return idx
    return None


def _candidate_doc_priority(label: str) -> int:
    if label in {"病案首页", "入院记录", "首次病程记录", "出院记录"}:
        return 0
    if "首次" in label or "死亡" in label or "会诊" in label or "授权" in label or "同意" in label:
        return 1
    return 2


def _raw_documents_from_candidate_hints(
    candidates: list[dict[str, Any]],
    line_index: dict[str, Any],
    *,
    boundary_docs: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    positions = _line_position_index(line_index)
    existing_start_positions: list[int] = []
    for doc in boundary_docs or []:
        if not isinstance(doc, dict):
            continue
        start_page = _safe_int(doc.get("start_page"))
        start_line = _safe_int(doc.get("start_line"))
        if start_page is None or start_line is None:
            continue
        position = positions.get((start_page, start_line))
        if position is not None:
            existing_start_positions.append(position)
    existing_start_positions = sorted(set(existing_start_positions))

    usable: list[dict[str, Any]] = []
    for item in candidates:
        if str(item.get("strength") or "") not in {"strong", "medium"}:
            continue
        page = _safe_int(item.get("page"))
        line = _safe_int(item.get("line"))
        if page is None or line is None or (page, line) not in positions:
            continue
        usable.append(item)
    usable.sort(
        key=lambda item: (
            positions.get((int(item.get("page") or 0), int(item.get("line") or 0)), 999999),
            _candidate_doc_priority(str(item.get("doc_type") or "")),
            -len(_norm_text(item.get("doc_type"))),
        )
    )

    by_position: dict[tuple[int, int], dict[str, Any]] = {}
    for item in usable:
        key = (int(item.get("page") or 0), int(item.get("line") or 0))
        existing = by_position.get(key)
        if existing is None or _candidate_doc_priority(str(item.get("doc_type") or "")) < _candidate_doc_priority(str(existing.get("doc_type") or "")):
            by_position[key] = item
    ordered = sorted(
        by_position.values(),
        key=lambda item: positions.get((int(item.get("page") or 0), int(item.get("line") or 0)), 999999),
    )

    raw_docs: list[dict[str, Any]] = []
    for idx, item in enumerate(ordered):
        start_pos = positions.get((int(item.get("page") or 0), int(item.get("line") or 0)), 0)
        next_pos = None
        for later in ordered[idx + 1:]:
            candidate_pos = positions.get((int(later.get("page") or 0), int(later.get("line") or 0)))
            if candidate_pos is not None and candidate_pos > start_pos:
                next_pos = candidate_pos
                break
        for boundary_pos in existing_start_positions:
            if boundary_pos <= start_pos:
                continue
            if next_pos is None or boundary_pos < next_pos:
                next_pos = boundary_pos
                break
        max_page = int(item.get("page") or 0) + MAX_CANDIDATE_SUPPLEMENT_PAGES - 1
        max_pos = _first_position_after_page(line_index, max_page)
        if max_pos is not None and max_pos > start_pos and (next_pos is None or max_pos < next_pos):
            next_pos = max_pos
        end_item = _line_at_position(line_index, (next_pos - 1) if next_pos is not None else len(line_index.get("lines") or []) - 1)
        if not end_item:
            continue
        raw_docs.append(
            {
                "doc_id": f"candidate_{idx + 1:04d}",
                "doc_type": str(item.get("doc_type") or "").strip(),
                "title": str(item.get("matched_keyword") or item.get("doc_type") or "").strip(),
                "start_page": int(item.get("page") or 0),
                "start_line": int(item.get("line") or 0),
                "end_page": int(end_item.get("page") or item.get("page") or 0),
                "end_line": int(end_item.get("line") or item.get("line") or 0),
                "evidence_quote": str(item.get("matched_keyword") or item.get("title_text") or item.get("plain_text") or item.get("line_text") or item.get("doc_type") or "").strip(),
                "confidence": 0.74 if str(item.get("strength") or "") == "strong" else 0.66,
                "uncertain_reason": None if str(item.get("strength") or "") == "strong" else "候选标题为中等强度，边界需复核。",
            }
        )
    return raw_docs


def _has_raw_document_type(raw_docs: list[dict[str, Any]], label: str, section_schema: dict[str, Any] | None) -> bool:
    for doc in raw_docs:
        if not isinstance(doc, dict):
            continue
        doc_type = _normalized_doc_type(doc.get("doc_type") or doc.get("display_name") or doc.get("title"), section_schema)
        if _norm_text(doc_type) == _norm_text(label):
            return True
    return False


def _page1_cover_sheet_raw_document(
    line_index: dict[str, Any],
    candidates: list[dict[str, Any]],
    existing_docs: list[dict[str, Any]],
    *,
    section_schema: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if _has_raw_document_type(existing_docs, "病案首页", section_schema):
        return None
    lines = [item for item in line_index.get("lines") or [] if isinstance(item, dict)]
    if not lines:
        return None
    first_page = min((_safe_int(item.get("page")) or 999999) for item in lines)
    first_page_lines = [item for item in lines if _safe_int(item.get("page")) == first_page]
    if not first_page_lines:
        return None
    first_line = first_page_lines[0]
    start_page = _safe_int(first_line.get("page"))
    start_line = _safe_int(first_line.get("line"))
    if start_page is None or start_line is None:
        return None
    head_text = "\n".join(
        str(item.get("plain_text") or item.get("title_text") or item.get("text") or "")
        for item in lines
        if (_safe_int(item.get("page")) or 0) in {start_page, start_page + 1}
    )
    anchor_hits = [anchor for anchor in COVER_SHEET_PAGE1_ANCHORS if _norm_text(anchor) in _norm_text(head_text)]
    if len(set(anchor_hits)) < 3:
        return None

    positions = _line_position_index(line_index)
    start_pos = positions.get((start_page, start_line))
    if start_pos is None:
        return None
    boundary_positions: list[int] = []
    for candidate in candidates:
        if str(candidate.get("strength") or "") not in {"strong", "medium"}:
            continue
        if _norm_text(candidate.get("doc_type")) == _norm_text("病案首页"):
            continue
        page = _safe_int(candidate.get("page"))
        line = _safe_int(candidate.get("line"))
        if page is None or line is None:
            continue
        pos = positions.get((page, line))
        if pos is not None and pos > start_pos:
            boundary_positions.append(pos)
    for doc in existing_docs:
        if not isinstance(doc, dict):
            continue
        if _normalized_doc_type(doc.get("doc_type") or doc.get("display_name") or doc.get("title"), section_schema) == "病案首页":
            continue
        page = _safe_int(doc.get("start_page"))
        line = _safe_int(doc.get("start_line"))
        if page is None or line is None:
            continue
        pos = positions.get((page, line))
        if pos is not None and pos > start_pos:
            boundary_positions.append(pos)

    next_pos = min(boundary_positions) if boundary_positions else None
    if next_pos is None:
        next_pos = _first_position_after_page(line_index, start_page + 1)
    end_item = _line_at_position(line_index, (next_pos - 1) if next_pos is not None else len(lines) - 1)
    if not end_item:
        return None
    quote_line = next(
        (
            item
            for item in lines
            if (_safe_int(item.get("page")) or 0) in {start_page, start_page + 1}
            and any(_norm_text(anchor) in _norm_text(item.get("text")) for anchor in anchor_hits)
        ),
        first_line,
    )
    quote = _quote_around(str(quote_line.get("text") or ""), tuple(anchor_hits), limit=120)
    return {
        "doc_id": "candidate_cover_sheet_page1",
        "doc_type": "病案首页",
        "title": "病案首页",
        "start_page": start_page,
        "start_line": start_line,
        "end_page": _safe_int(end_item.get("page")) or start_page,
        "end_line": _safe_int(end_item.get("line")) or start_line,
        "evidence_quote": quote,
        "confidence": 0.86,
        "uncertain_reason": None,
    }


def _raw_doc_matches_existing_candidate(
    candidate: dict[str, Any],
    existing: dict[str, Any],
    *,
    section_schema: dict[str, Any] | None,
) -> bool:
    candidate_type = _normalized_doc_type(candidate.get("doc_type") or candidate.get("title"), section_schema)
    existing_type = _normalized_doc_type(existing.get("doc_type") or existing.get("display_name") or existing.get("title"), section_schema)
    if candidate_type and existing_type and candidate_type != existing_type:
        return False

    candidate_page = _safe_int(candidate.get("start_page"))
    candidate_line = _safe_int(candidate.get("start_line"))
    existing_page = _safe_int(existing.get("start_page"))
    existing_line = _safe_int(existing.get("start_line"))
    if None not in (candidate_page, candidate_line, existing_page, existing_line):
        return candidate_page == existing_page and abs(int(candidate_line) - int(existing_line)) <= 2

    candidate_quote = _norm_text(candidate.get("evidence_quote") or candidate.get("title"))
    existing_quote = _norm_text(existing.get("evidence_quote") or existing.get("title"))
    if candidate_quote and existing_quote:
        return candidate_quote in existing_quote or existing_quote in candidate_quote
    return False


def _supplement_raw_documents_from_candidates(
    raw_docs: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    line_index: dict[str, Any],
    *,
    section_schema: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    supplements: list[dict[str, Any]] = []
    for candidate_doc in _raw_documents_from_candidate_hints(candidates, line_index, boundary_docs=raw_docs):
        if any(
            _raw_doc_matches_existing_candidate(candidate_doc, existing, section_schema=section_schema)
            for existing in [*raw_docs, *supplements]
        ):
            continue
        supplements.append(candidate_doc)
    return supplements


def _quote_around(text: str, anchors: tuple[str, ...], *, limit: int = 180) -> str:
    raw = str(text or "").strip()
    if len(raw) <= limit:
        return raw
    compact_raw = _norm_text(raw)
    for anchor in anchors:
        normalized_anchor = _norm_text(anchor)
        if not normalized_anchor:
            continue
        compact_pos = compact_raw.find(normalized_anchor)
        if compact_pos < 0:
            continue
        raw_pos = raw.find(anchor)
        if raw_pos < 0:
            raw_pos = max(0, min(len(raw), compact_pos))
        start = max(0, raw_pos)
        return raw[start:start + limit].strip()
    return raw[:limit].strip()


def _line_quote_item(
    line: dict[str, Any],
    *,
    key: str,
    label: str,
    value: Any = True,
    confidence: float = 0.78,
    anchors: tuple[str, ...] = (),
) -> dict[str, Any]:
    raw_text = str(line.get("text") or "").strip()
    return {
        "fact_key": key,
        "label": label,
        "value": value,
        "value_text": str(value if not isinstance(value, bool) else ("true" if value else "false")),
        "page": _safe_int(line.get("page")),
        "line": _safe_int(line.get("line")),
        "evidence_quote": _quote_around(raw_text, anchors or (label, key), limit=180),
        "confidence": confidence,
        "uncertain_reason": None,
    }


def _line_in_source_range(page: int | None, line: int | None, source_range: dict[str, Any]) -> bool:
    if page is None or line is None:
        return False
    sp = _safe_int(source_range.get("start_page"))
    ep = _safe_int(source_range.get("end_page"))
    if sp is None or ep is None:
        return False
    sl = _safe_int(source_range.get("start_line"))
    el = _safe_int(source_range.get("end_line"))
    if page < sp or page > ep:
        return False
    if page == sp and sl is not None and line < sl:
        return False
    if page == ep and el is not None and line > el:
        return False
    return True


def _doc_contains_line(doc: dict[str, Any], *, page: int | None, line: int | None) -> bool:
    return any(
        isinstance(source_range, dict) and _line_in_source_range(page, line, source_range)
        for source_range in doc.get("source_ranges") or []
    )


def _doc_label_matches(doc: dict[str, Any], labels: tuple[str, ...]) -> bool:
    compact_doc = _norm_text(" ".join(str(doc.get(key) or "") for key in ("section_type", "display_name", "title")))
    if not compact_doc:
        return False
    for label in labels:
        compact_label = _norm_text(label)
        if compact_label and (compact_label in compact_doc or compact_doc in compact_label):
            return True
    return False


def _candidate_fact_allowed_labels(fact_key: str) -> tuple[str, ...]:
    if fact_key in CANDIDATE_FACT_ALLOWED_DOC_LABELS:
        return CANDIDATE_FACT_ALLOWED_DOC_LABELS[fact_key]
    for prefix, labels in CANDIDATE_FACT_ALLOWED_DOC_PREFIXES:
        if fact_key.startswith(prefix):
            return labels
    return ()


def _candidate_fact_doc_for_line(fact: dict[str, Any], docs: list[dict[str, Any]]) -> dict[str, Any] | None:
    page = _safe_int(fact.get("page"))
    line = _safe_int(fact.get("line"))
    candidates = [
        doc
        for doc in docs
        if isinstance(doc, dict)
        and (doc.get("classification") or {}).get("status") == "present"
        and _doc_contains_line(doc, page=page, line=line)
    ]
    if not candidates:
        return None
    allowed = _candidate_fact_allowed_labels(str(fact.get("fact_key") or ""))
    allowed_candidates = [doc for doc in candidates if allowed and _doc_label_matches(doc, allowed)]
    selected = allowed_candidates or candidates
    return sorted(
        selected,
        key=lambda doc: (
            len(doc.get("pages") or []),
            int(doc.get("char_count") or 0),
            str(doc.get("doc_id") or ""),
        ),
    )[0]


def _scope_candidate_fact_items(raw_facts: list[dict[str, Any]], docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    scoped: list[dict[str, Any]] = []
    for fact in raw_facts:
        if not isinstance(fact, dict):
            continue
        fact_key = str(fact.get("fact_key") or "").strip()
        allowed = _candidate_fact_allowed_labels(fact_key)
        doc = _candidate_fact_doc_for_line(fact, docs)
        item = dict(fact)
        if doc:
            item["doc_id"] = doc.get("doc_id")
            item["doc_type"] = doc.get("section_type") or doc.get("display_name")
        if not allowed:
            item["source_scope_status"] = "validated" if doc else "doc_boundary_uncertain"
            if not doc:
                item["uncertain_reason"] = item.get("uncertain_reason") or "候选事实无法映射到稳定文书边界。"
            scoped.append(item)
            continue
        if not doc:
            item["source_scope_status"] = "doc_boundary_uncertain"
            item["allowed_doc_labels"] = list(allowed)
            item["uncertain_reason"] = item.get("uncertain_reason") or f"候选事实未能映射到{', '.join(allowed)}文书范围。"
        elif not _doc_label_matches(doc, allowed):
            item["source_scope_status"] = "source_scope_mismatch"
            item["allowed_doc_labels"] = list(allowed)
            item["uncertain_reason"] = item.get("uncertain_reason") or (
                f"候选事实落在“{doc.get('section_type') or doc.get('display_name') or doc.get('doc_id')}”，"
                f"不属于要求来源：{', '.join(allowed)}。"
            )
        else:
            item["source_scope_status"] = "validated"
            item["allowed_doc_labels"] = list(allowed)
        scoped.append(item)
    return scoped


_CANDIDATE_DATETIME_PATTERN = re.compile(
    r"20\d{2}\s*[-年./]\s*\d{1,2}\s*[-月./]\s*\d{1,2}\s*日?\s*"
    r"\d{1,2}\s*[:：时]\s*\d{1,2}(?:\s*[:：]\s*\d{1,2})?\s*分?"
)

_ADMISSION_REQUIRED_FIELD_ALIASES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "admission_record_general_info_present": ("一般项目", "入院记录一般项目", ("患者姓名", "性别", "年龄", "民族", "婚姻", "入院时间", "记录时间", "病史陈述者")),
    "admission_record_chief_complaint_present": ("主诉", "入院记录主诉", ("主诉",)),
    "admission_record_present_illness_present": ("现病史", "入院记录现病史", ("现病史",)),
    "admission_record_past_history_present": ("既往史", "入院记录既往史", ("既往史",)),
    "admission_record_personal_history_present": ("个人史", "入院记录个人史", ("个人史",)),
    "admission_record_marriage_history_present": ("婚姻史", "入院记录婚姻史", ("婚姻史", "婚育史", "月经及婚姻史")),
    "admission_record_menstrual_reproductive_history_present": ("月经生育史", "入院记录月经生育史", ("月经", "生育史", "月经及婚姻史")),
    "admission_record_family_history_present": ("家族史", "入院记录家族史", ("家族史",)),
    "admission_record_physical_exam_present": ("体格检查", "入院记录体格检查", ("体格检查",)),
    "admission_record_specialty_exam_present": ("专科情况", "入院记录专科情况", ("专科情况", "专科检查")),
    "admission_record_auxiliary_exam_present": ("辅助检查", "入院记录辅助检查", ("辅助检查",)),
    "admission_record_initial_diagnosis_present": ("初步诊断", "入院记录初步诊断", ("初步诊断",)),
    "admission_record_doctor_signature_present": ("医师签名", "入院记录医师签名", ("医师签名", "记录医师", "签名")),
}

_PHYSICAL_EXAM_FIELD_ALIASES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "admission_physical_vitals_present": ("生命体征", "体格检查生命体征", ("T", "P", "R", "BP", "Bp")),
    "admission_physical_general_condition_present": ("一般情况", "体格检查一般情况", ("患者老年", "发育", "营养", "意识", "精神")),
    "admission_physical_skin_mucosa_present": ("皮肤黏膜", "体格检查皮肤黏膜", ("皮肤", "黏膜", "粘膜")),
    "admission_physical_lymph_nodes_present": ("全身浅表淋巴结", "体格检查全身浅表淋巴结", ("浅表淋巴结", "淋巴结")),
    "admission_physical_head_organs_present": ("头部及器官", "体格检查头部及器官", ("头颅", "眼", "耳", "鼻", "口", "咽")),
    "admission_physical_neck_present": ("颈部", "体格检查颈部", ("颈部", "颈软", "气管", "甲状腺")),
    "admission_physical_chest_present": ("胸部", "体格检查胸部", ("胸廓", "双肺", "心前区", "心率", "瓣膜")),
    "admission_physical_abdomen_present": ("腹部", "体格检查腹部", ("腹部", "肝", "脾", "Murphy", "肠鸣音")),
    "admission_physical_rectum_anus_present": ("直肠肛门", "体格检查直肠肛门", ("直肠", "肛门")),
    "admission_physical_external_genitalia_present": ("外生殖器", "体格检查外生殖器", ("外生殖器",)),
    "admission_physical_spine_present": ("脊柱", "体格检查脊柱", ("脊柱",)),
    "admission_physical_limbs_present": ("四肢", "体格检查四肢", ("四肢", "双下肢")),
    "admission_physical_neurology_present": ("神经系统", "体格检查神经系统", ("肌力", "反射", "巴彬斯基", "脑膜刺激征")),
}


def _datetime_text_after_label(text: str, labels: tuple[str, ...]) -> str | None:
    raw = str(text or "")
    for label in labels:
        pattern = re.compile(re.escape(label) + r"\s*[:：]?\s*(?P<value>" + _CANDIDATE_DATETIME_PATTERN.pattern + ")")
        match = pattern.search(raw)
        if match:
            return re.sub(r"\s+", " ", match.group("value")).strip()
    fallback = _CANDIDATE_DATETIME_PATTERN.search(raw)
    return re.sub(r"\s+", " ", fallback.group(0)).strip() if fallback else None


def _candidate_fact_items(line_index: dict[str, Any]) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = []
    lines = [item for item in line_index.get("lines") or [] if isinstance(item, dict)]
    admission_hits: set[str] = set()
    physical_hits: set[str] = set()
    admission_active = False
    admission_general_alias_hits: set[str] = set()
    admission_general_line: dict[str, Any] | None = None
    admission_stop_markers = (
        "首次病程记录",
        "病程记录",
        "出院记录",
        "手术记录",
        "麻醉记录",
        "会诊记录",
        "抢救记录",
        "死亡记录",
        "死亡病例讨论",
        "医嘱单",
        "知情同意书",
        "授权委托书",
    )
    for item in lines:
        text = str(item.get("text") or "")
        compact = _norm_text(text)
        if "入院记录" in compact:
            admission_active = True
        elif admission_active and any(marker in compact for marker in admission_stop_markers):
            admission_active = False
        if admission_active:
            for key, (_field_label, fact_label, aliases) in _ADMISSION_REQUIRED_FIELD_ALIASES.items():
                if key in admission_hits:
                    continue
                if key == "admission_record_general_info_present":
                    for alias in aliases:
                        if _norm_text(alias) in compact:
                            admission_general_alias_hits.add(alias)
                            if admission_general_line is None or "入院" in compact or "记录时间" in compact:
                                admission_general_line = item
                    continue
                if not any(_norm_text(alias) in compact for alias in aliases):
                    continue
                facts.append(_line_quote_item(item, key=key, label=fact_label, confidence=0.74, anchors=aliases))
                admission_hits.add(key)
            for key, (_field_label, fact_label, aliases) in _PHYSICAL_EXAM_FIELD_ALIASES.items():
                if key in physical_hits:
                    continue
                if key == "admission_physical_vitals_present":
                    if not re.search(r"\bT\s*\d", text) or not re.search(r"\bP\s*\d", text) or not re.search(r"\bR\s*\d", text) or not re.search(r"\bB[Pp]\s*\d", text):
                        continue
                elif not any(_norm_text(alias) in compact for alias in aliases):
                    continue
                facts.append(_line_quote_item(item, key=key, label=fact_label, confidence=0.74, anchors=aliases))
                physical_hits.add(key)
        if "出院医嘱" in compact and any(token in compact for token in ("不适随诊", "随诊", "复诊", "复查")):
            facts.append(_line_quote_item(item, key="discharge_followup_instruction_present", label="出院医嘱含复诊/复查/随诊告知", anchors=("出院医嘱", "不适随诊", "随诊")))
        if "鉴别诊断" in compact:
            facts.append(_line_quote_item(item, key="first_progress_differential_diagnosis_present", label="首次病程记录含鉴别诊断", anchors=("鉴别诊断",)))
        if "入院时间" in compact or "入院日期" in compact or re.search(r"入院(?:时间|日期)?[:：]?\d{4}[-年./]\d{1,2}", text):
            facts.append(_line_quote_item(item, key="cover_sheet_admission_time", label="病案首页入院时间", value=text, confidence=0.72, anchors=("入院时间", "入院")))
        if "出院时间" in compact or "出院日期" in compact or re.search(r"出院(?:时间|日期)?[:：]?\d{4}[-年./]\d{1,2}", text):
            facts.append(_line_quote_item(item, key="cover_sheet_discharge_time", label="病案首页出院时间", value=text, confidence=0.72, anchors=("出院时间", "出院")))
        if "实际住院" in compact or "住院天数" in compact:
            facts.append(_line_quote_item(item, key="cover_sheet_actual_stay_days", label="病案首页实际住院天数", value=text, confidence=0.72, anchors=("实际住院", "住院天数")))
        if "主要诊断" in compact:
            facts.append(_line_quote_item(item, key="cover_sheet_primary_diagnosis", label="病案首页主要诊断", value=text, confidence=0.72, anchors=("主要诊断",)))
        if "申请时间" in compact:
            value = _datetime_text_after_label(text, ("申请时间",))
            if value:
                facts.append(_line_quote_item(item, key="consultation_request_time", label="会诊申请时间", value=value, confidence=0.76, anchors=("申请时间", value)))
        if "会诊" in compact and ("到达时间" in compact or "会诊时间" in compact):
            value = _datetime_text_after_label(text, ("急会诊到达时间", "会诊到达时间", "到达时间", "会诊时间"))
            if value:
                facts.append(_line_quote_item(item, key="consultation_arrival_time", label="会诊到达时间", value=value, confidence=0.76, anchors=("到达时间", value)))
        if "会诊" in compact and "记录时间" in compact:
            value = _datetime_text_after_label(text, ("记录时间",))
            if value:
                facts.append(_line_quote_item(item, key="consultation_opinion_time", label="会诊意见/记录时间", value=value, confidence=0.72, anchors=("记录时间", value)))
        if "死亡时间" in compact:
            value = _datetime_text_after_label(text, ("死亡时间",))
            if value:
                facts.append(_line_quote_item(item, key="death_time", label="死亡时间", value=value, confidence=0.78, anchors=("死亡时间", value)))
        if "讨论日期" in compact:
            value = _datetime_text_after_label(text, ("讨论日期",))
            if value:
                facts.append(_line_quote_item(item, key="death_discussion_time", label="死亡病例讨论时间", value=value, confidence=0.78, anchors=("讨论日期", value)))

    upper_round_markers = ("主任医师查房", "副主任医师查房", "主治医师查房", "上级医师查房", "三级查房")
    plan_markers = ("诊疗计划", "治疗计划", "继续", "完善", "予以", "给予", "治疗", "观察", "嘱")
    datetime_pattern = re.compile(r"20\d{2}\D{1,3}\d{1,2}\D{1,3}\d{1,2}\D{0,8}\d{1,2}\s*[:：时]\s*\d{1,2}")
    for index, item in enumerate(lines):
        text = str(item.get("text") or "")
        compact = _norm_text(text)
        if not any(marker in compact for marker in upper_round_markers):
            continue
        nearby = lines[max(0, index - 2): min(len(lines), index + 8)]
        for neighbor in nearby[:5]:
            neighbor_text = str(neighbor.get("text") or "")
            match = datetime_pattern.search(neighbor_text)
            if match:
                facts.append(
                    _line_quote_item(
                        neighbor,
                        key="first_superior_round_time",
                        label="首次上级医师查房时间",
                        value=match.group(0),
                        confidence=0.74,
                        anchors=(match.group(0),),
                    )
                )
                break
        for neighbor in nearby:
            neighbor_text = str(neighbor.get("text") or "")
            neighbor_compact = _norm_text(neighbor_text)
            if len(neighbor_compact) >= 12 and any(marker in neighbor_compact for marker in plan_markers):
                facts.append(
                    _line_quote_item(
                        neighbor,
                        key="first_superior_round_has_plan",
                        label="首次上级医师查房含诊疗计划或嘱托",
                        value=True,
                        confidence=0.72,
                        anchors=plan_markers,
                    )
                )
                break
    if "admission_record_general_info_present" not in admission_hits and admission_general_line and len(admission_general_alias_hits) >= 4:
        _field_label, fact_label, aliases = _ADMISSION_REQUIRED_FIELD_ALIASES["admission_record_general_info_present"]
        facts.append(
            _line_quote_item(
                admission_general_line,
                key="admission_record_general_info_present",
                label=fact_label,
                confidence=0.74,
                anchors=aliases,
            )
        )
    return _dedupe_dicts(facts, ("fact_key", "page", "line"))


def _coerce_confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.5
    return max(0.0, min(1.0, number))


def _normalized_doc_type(value: Any, section_schema: dict[str, Any] | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    labels = [item["label"] for item in _schema_section_defs(section_schema)]
    compact = _norm_text(text)
    for label in labels:
        label_compact = _norm_text(label)
        if compact == label_compact:
            return label
    for label in labels:
        label_compact = _norm_text(label)
        if label_compact and (label_compact in compact or compact in label_compact):
            return label
    return text


def _stable_doc_sort_key(doc: dict[str, Any]) -> tuple[int, int, str]:
    try:
        page = int(doc.get("start_page") or 999999)
    except (TypeError, ValueError):
        page = 999999
    try:
        line = int(doc.get("start_line") or 999999)
    except (TypeError, ValueError):
        line = 999999
    return page, line, str(doc.get("title") or doc.get("doc_type") or "")


def _document_from_llm_item(
    item: dict[str, Any],
    *,
    index: int,
    section_schema: dict[str, Any] | None,
    line_index: dict[str, Any],
    full_ocr_text: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    doc_type = _normalized_doc_type(item.get("doc_type") or item.get("display_name") or item.get("title"), section_schema)
    title = str(item.get("title") or doc_type or f"文书 {index + 1}").strip()
    range_text = text_from_ocr_range(
        line_index,
        start_page=item.get("start_page"),
        start_line=item.get("start_line"),
        end_page=item.get("end_page"),
        end_line=item.get("end_line"),
    )
    quote = str(item.get("evidence_quote") or "").strip()
    quote_candidates = [quote, title, doc_type]
    landed_quote = next(
        (
            candidate
            for candidate in quote_candidates
            if str(candidate or "").strip() and range_text and quote_lands_in_text(str(candidate), range_text)
        ),
        "",
    )
    quote_valid = bool(landed_quote)
    quote_lands_elsewhere = quote_lands_in_text(quote, full_ocr_text) if quote and not quote_valid else False
    if quote_valid:
        quote = landed_quote
    confidence = _coerce_confidence(item.get("confidence"))
    uncertain_reason = str(item.get("uncertain_reason") or "").strip()
    validation_status = "validated" if quote_valid else "failed"
    classification_status = "present" if quote_valid and confidence >= 0.7 and doc_type else "uncertain"
    if not quote:
        uncertain_reason = uncertain_reason or "LLM 未提供可校验的文书 quote。"
    elif not quote_valid:
        if quote_lands_elsewhere:
            uncertain_reason = uncertain_reason or "文书 quote 能在 OCR 中找到，但页码/行号范围不匹配。"
        else:
            uncertain_reason = uncertain_reason or "文书 quote 未能在 OCR 原文中校验通过。"
    if not range_text:
        uncertain_reason = uncertain_reason or "文书页码/行号范围无效，无法回取正文。"
    doc = {
        "doc_id": f"doc_{index + 1:04d}",
        "source_doc_id": str(item.get("doc_id") or "").strip() or None,
        "source_section_index": None,
        "section_type": doc_type,
        "display_name": doc_type or title,
        "title": title,
        "semantic_roles": (_role_index(section_schema).get(doc_type) or {}).get("roles") or [],
        "pages": sorted(
            {
                page
                for page in (
                    _safe_int(item.get("start_page")),
                    _safe_int(item.get("end_page")),
                )
                if page is not None
            }
        ),
        "page_range": {"start": _safe_int(item.get("start_page")), "end": _safe_int(item.get("end_page"))},
        "source_ranges": [
            {
                "start_page": _safe_int(item.get("start_page")),
                "start_line": _safe_int(item.get("start_line")),
                "end_page": _safe_int(item.get("end_page")),
                "end_line": _safe_int(item.get("end_line")),
            }
        ],
        "char_count": len(range_text),
        "text_preview": _compact_preview(range_text),
        "evidence_quote": quote,
        "classification": {
            "status": classification_status,
            "confidence_level": "high" if classification_status == "present" else "low",
            "confidence": confidence,
            "reason": "LLM-first 地图识别并通过 quote 校验。" if classification_status == "present" else uncertain_reason,
            "quote_validation_status": validation_status,
        },
    }
    warning = {
        "code": "llm_document_quote_validation_failed",
        "doc_id": doc["doc_id"],
        "message": uncertain_reason,
    } if classification_status != "present" else {}
    return doc, warning


def _safe_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _fact_from_llm_item(
    item: dict[str, Any],
    *,
    kind: str,
    full_ocr_text: str,
    doc_text_by_id: dict[str, str],
    doc_id_map: dict[str, str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    quote = str(item.get("evidence_quote") or "").strip()
    confidence = _coerce_confidence(item.get("confidence"))
    uncertain_reason = str(item.get("uncertain_reason") or "").strip()
    raw_doc_id = str(item.get("doc_id") or "").strip()
    resolved_doc_id = doc_id_map.get(raw_doc_id, raw_doc_id or None)
    source_scope_status = str(item.get("source_scope_status") or "").strip() or None
    if resolved_doc_id and resolved_doc_id in doc_text_by_id:
        quote_valid = quote_lands_in_text(quote, doc_text_by_id.get(resolved_doc_id) or "")
    else:
        quote_valid = quote_lands_in_text(quote, full_ocr_text)
    force_uncertain_reason = ""
    if source_scope_status in {"source_scope_mismatch", "doc_boundary_uncertain"}:
        force_uncertain_reason = uncertain_reason or source_scope_status
    elif kind == "qc_ready_fact" and not resolved_doc_id:
        force_uncertain_reason = "质控可用事实缺少来源文书 doc_id。"
    if not quote_valid:
        uncertain_reason = uncertain_reason or "事实 quote 未能在 OCR 原文中校验通过。"
    if force_uncertain_reason:
        uncertain_reason = force_uncertain_reason
    validation_status = "validated" if quote_valid and confidence >= 0.6 and not force_uncertain_reason else "uncertain"
    fact = {
        "kind": kind,
        "fact_key": str(item.get("fact_key") or item.get("event_key") or "").strip(),
        "event_key": str(item.get("event_key") or item.get("fact_key") or "").strip(),
        "label": str(item.get("label") or "").strip(),
        "value": item.get("value"),
        "value_text": str(item.get("value_text") or item.get("time_text") or item.get("value") or "").strip(),
        "time_text": str(item.get("time_text") or item.get("value_text") or "").strip(),
        "doc_id": resolved_doc_id,
        "doc_type": str(item.get("doc_type") or "").strip() or None,
        "page": _safe_int(item.get("page")),
        "line": _safe_int(item.get("line")),
        "evidence_quote": quote,
        "confidence": confidence,
        "validation_status": validation_status,
        "source_scope_status": source_scope_status,
        "uncertain_reason": None if validation_status == "validated" else uncertain_reason,
    }
    warning = {
        "code": "llm_fact_quote_validation_failed",
        "fact_key": fact["fact_key"] or fact["event_key"],
        "message": uncertain_reason,
    } if fact["validation_status"] != "validated" else {}
    return fact, warning


def _inventory_from_documents(
    *,
    section_schema: dict[str, Any] | None,
    docs: list[dict[str, Any]],
    all_text: str,
    title_signal_text: str,
    warnings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    inventory: list[dict[str, Any]] = []
    for definition in _schema_section_defs(section_schema):
        label = definition["label"]
        present_docs = [
            doc
            for doc in docs
            if doc.get("section_type") == label
            and (doc.get("classification") or {}).get("status") == "present"
        ]
        uncertain_docs = [
            doc
            for doc in docs
            if doc.get("section_type") == label
            and (doc.get("classification") or {}).get("status") != "present"
        ]
        if present_docs:
            inventory.append(
                {
                    "label": label,
                    "status": "present",
                    "required": bool(definition.get("required")),
                    "confidence_level": "high",
                    "doc_ids": [doc["doc_id"] for doc in present_docs],
                    "reason": "LLM-first 地图识别该文书，且 quote/范围已通过后端校验。",
                }
            )
            continue
        suspected = bool(uncertain_docs) or _contains_any(title_signal_text, _document_title_keywords(label, definition.get("keywords") or []))
        if suspected:
            status = "uncertain"
            confidence = "low"
            reason = "OCR 页首标题区存在疑似该文书的标题信号，但 LLM 地图未能稳定校验文书边界。"
        elif label in CORE_REQUIRED_DOC_LABELS and not warnings:
            status = "absent"
            confidence = "high"
            reason = "核心必需文书未被 LLM-first 地图识别，且未发现解析告警或页首标题信号。"
        else:
            status = "uncertain" if definition.get("required") else "absent"
            confidence = "low" if definition.get("required") else "medium"
            reason = "当前地图未稳定识别该类文书；不自动作为明确缺陷。"
        inventory.append(
            {
                "label": label,
                "status": status,
                "required": bool(definition.get("required")),
                "confidence_level": confidence,
                "doc_ids": [doc["doc_id"] for doc in uncertain_docs],
                "reason": reason,
            }
        )
    return inventory


def _merge_features(*features: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for item in features:
        if not isinstance(item, dict):
            continue
        for key, value in item.items():
            if key not in merged:
                merged[key] = value
            elif isinstance(value, bool):
                merged[key] = bool(merged.get(key)) or value
            elif value not in (None, "", [], {}):
                merged[key] = value
    return merged


def _dedupe_dicts(items: list[dict[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, ...]] = set()
    for item in items:
        identity = tuple(_norm_text(item.get(key)) for key in keys)
        if identity in seen:
            continue
        seen.add(identity)
        result.append(item)
    return result


def _fact_extractor_documents(docs: list[dict[str, Any]], line_index: dict[str, Any]) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    seen_by_label: dict[str, int] = {}
    for doc in sorted(docs, key=lambda item: (_safe_int((item.get("page_range") or {}).get("start")) or 999999, str(item.get("doc_id") or ""))):
        if (doc.get("classification") or {}).get("status") != "present":
            continue
        label = str(doc.get("section_type") or doc.get("display_name") or "").strip()
        if label not in FACT_EXTRACTOR_ALLOWED_LABELS:
            continue
        count = seen_by_label.get(label, 0)
        if count >= FACT_EXTRACTOR_DOC_LIMITS.get(label, 1):
            continue
        text = _doc_text_with_line_ids(doc, line_index)
        if not text.strip():
            continue
        selected.append(
            {
                "doc_id": doc.get("doc_id"),
                "doc_type": label,
                "title": doc.get("title") or doc.get("display_name") or label,
                "pages": doc.get("pages") or [],
                "source_ranges": doc.get("source_ranges") or [],
                "text_with_line_ids": text,
            }
        )
        seen_by_label[label] = count + 1
    return selected


def _fact_extractor_batches(
    docs: list[dict[str, Any]],
    *,
    max_docs: int = 3,
    max_chars: int = 11500,
) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_chars = 0
    for doc in docs:
        doc_chars = len(str(doc.get("text_with_line_ids") or ""))
        if current and (len(current) >= max_docs or current_chars + doc_chars > max_chars):
            batches.append(current)
            current = []
            current_chars = 0
        current.append(doc)
        current_chars += doc_chars
    if current:
        batches.append(current)
    return batches


def _extract_fact_layer_with_llm(
    *,
    client: Any,
    case_id: str,
    run_id: str,
    docs: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    started = time.monotonic()
    raw_extracted: list[dict[str, Any]] = []
    raw_qc_ready: list[dict[str, Any]] = []
    raw_timeline: list[dict[str, Any]] = []
    features: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    llm_calls = 0
    llm_elapsed_ms = 0
    llm_meta: list[dict[str, Any]] = []
    batches = _fact_extractor_batches(docs)
    for index, batch in enumerate(batches):
        context = {
            "schema_version": "chart_qc_0603_fact_layer_v1",
            "run_id": run_id,
            "case_id": case_id,
            "batch_index": index,
            "batch_count": len(batches),
            "documents": batch,
            "requested_fact_keys": [
                "cover_sheet_admission_time",
                "cover_sheet_discharge_time",
                "cover_sheet_actual_stay_days",
                "cover_sheet_primary_diagnosis",
                "admission_record_has_required_fields",
                "discharge_followup_instruction_present",
                "first_progress_differential_diagnosis_present",
                "first_progress_record_time",
                "first_superior_round_time",
                "first_superior_round_has_plan",
                "first_superior_round_with_plan_within_48h",
                "consultation_request_time",
                "consultation_arrival_time",
                "consultation_opinion_time",
                "death_time",
                "death_discussion_time",
                "authorization_form_present",
                "informed_consent_present",
                "surgery_consent_present",
                "anesthesia_consent_present",
                "transfusion_consent_present",
            ],
            "policy": {
                "quote_required": True,
                "backend_will_validate_quotes": True,
                "do_not_emit_qc_status": True,
                "unknown_facts_may_be_omitted": True,
                "max_facts_per_batch": 12,
                "max_timeline_events_per_batch": 8,
                "max_quote_chars": 100,
            },
        }
        raw, meta = client.call_structured(
            task_name="chart_qc_0603_fact_extractor",
            context=context,
            output_model=ChartQc0603MapBuilderResult,
            deterministic=True,
        )
        llm_calls += 1
        try:
            llm_elapsed_ms += int(meta.get("elapsed_ms") or 0)
        except (TypeError, ValueError):
            pass
        llm_meta.append(
            {
                "llm_mode": meta.get("llm_mode"),
                "model": meta.get("model") or meta.get("model_name"),
                "validation_error": meta.get("validation_error"),
                "remote_error": meta.get("remote_error"),
            }
        )
        raw_extracted.extend([item for item in raw.get("extracted_facts") or [] if isinstance(item, dict)])
        raw_qc_ready.extend([item for item in raw.get("qc_ready_facts") or [] if isinstance(item, dict)])
        raw_timeline.extend([item for item in raw.get("timeline") or [] if isinstance(item, dict)])
        for key in ("possible_case_features", "case_features"):
            if isinstance(raw.get(key), dict):
                features.append(raw[key])
        warnings.extend([item for item in raw.get("warnings") or [] if isinstance(item, dict)])
    stats = {
        "fact_extractor_llm_calls": llm_calls,
        "fact_extractor_llm_elapsed_ms": llm_elapsed_ms,
        "fact_extractor_elapsed_ms": int((time.monotonic() - started) * 1000),
        "fact_extractor_batches": len(batches),
        "fact_extractor_docs": len(docs),
        "fact_extractor_llm_meta": llm_meta,
    }
    return raw_extracted, raw_qc_ready, raw_timeline, features, warnings, stats


def build_medical_record_map_with_llm(
    *,
    case_id: str,
    case_version: int,
    run_id: str,
    section_schema_hash: str,
    section_schema: dict[str, Any] | None,
    parsed_pages: list[dict[str, Any]] | None,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    from app.llm.client import get_llm_client

    started = time.monotonic()
    line_index = build_ocr_line_index(parsed_pages)
    lines = list(line_index.get("lines") or [])
    full_ocr_text = "\n".join(str(item.get("text") or "") for item in lines)
    title_signal_text = _page_title_signal_text(lines)
    if not lines:
        raise ValueError("llm_map_no_ocr_lines")

    allowed_types = _allowed_document_types(section_schema)
    windows = _line_windows(lines)
    client = get_llm_client()
    raw_docs: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    llm_calls = 0
    llm_elapsed_ms = 0
    llm_meta: list[dict[str, Any]] = []
    all_candidate_hints: list[dict[str, Any]] = []
    map_source = "llm"

    for index, window in enumerate(windows):
        candidate_hints = _candidate_document_hints(window, allowed_types)
        all_candidate_hints.extend(candidate_hints)
        context = {
            "schema_version": "chart_qc_0603_medical_record_map_v1",
            "run_id": run_id,
            "case_id": case_id,
            "window_index": index,
            "window_count": len(windows),
            "strict_output_contract": {
                "task": "medical_record_map_builder",
                "required_top_level_keys": [
                    "documents",
                    "warnings",
                ],
                "forbidden_top_level_keys": ["overall_summary", "overall_risk_level", "findings", "results"],
                "documents_must_be_non_empty_when_candidate_hints_present": True,
                "do_not_emit_final_qc_status": True,
                "documents_only": True,
            },
            "allowed_document_types": allowed_types,
            "candidate_document_hints": candidate_hints,
            "ocr_text_with_line_ids": _window_text(window),
            "policy": {
                "do_not_return_full_document_text": True,
                "quote_required_for_documents": True,
                "backend_will_validate_quotes": True,
                "document_boundaries_from_page_title_region": True,
                "ignore_body_mentions_for_document_inventory": True,
                "uncertain_when_boundary_or_quote_is_unstable": True,
                "output_priority": "documents_first",
                "do_not_extract_facts": True,
                "do_not_extract_timeline": True,
                "do_not_extract_case_features": True,
                "max_quote_chars": 80,
            },
        }
        raw, meta = client.call_structured(
            task_name="chart_qc_0603_map_builder",
            context=context,
            output_model=ChartQc0603MapBuilderResult,
            deterministic=True,
        )
        llm_calls += 1
        try:
            llm_elapsed_ms += int(meta.get("elapsed_ms") or 0)
        except (TypeError, ValueError):
            pass
        llm_meta.append(
            {
                "llm_mode": meta.get("llm_mode"),
                "model": meta.get("model") or meta.get("model_name"),
                "validation_error": meta.get("validation_error"),
                "remote_error": meta.get("remote_error"),
            }
        )
        raw_docs.extend([item for item in raw.get("documents") or [] if isinstance(item, dict)])
        warnings.extend([item for item in raw.get("warnings") or [] if isinstance(item, dict)])

    candidate_supplement_count = 0
    if all_candidate_hints:
        candidate_supplements = _supplement_raw_documents_from_candidates(
            raw_docs,
            all_candidate_hints,
            line_index,
            section_schema=section_schema,
        )
    else:
        candidate_supplements = []
    cover_sheet_fallback = _page1_cover_sheet_raw_document(
        line_index,
        all_candidate_hints,
        [*raw_docs, *candidate_supplements],
        section_schema=section_schema,
    )
    cover_sheet_page1_fallback_used = False
    if cover_sheet_fallback:
        candidate_supplements.append(cover_sheet_fallback)
        cover_sheet_page1_fallback_used = True
        warnings.append(
            {
                "code": "cover_sheet_page1_fallback",
                "message": "OCR 首页未出现稳定的病案首页标题，但第一页起始区域包含首页结构化字段，已按第一页起始到首个强文书标题生成病案首页文书。",
            }
        )

    if not raw_docs and candidate_supplements:
        raw_docs = candidate_supplements
        candidate_supplement_count = len(candidate_supplements)
        map_source = "llm_candidate_repair"
        warnings.append(
            {
                "code": "llm_map_empty_repaired_from_candidates",
                "message": "LLM 地图任务返回空文书，已使用 OCR 行号候选生成可校验地图；仍按 quote 校验，不直接生成质控结论。",
            }
        )
    elif candidate_supplements:
        raw_docs.extend(candidate_supplements)
        candidate_supplement_count = len(candidate_supplements)
        map_source = "llm_candidate_augmented"
        warnings.append(
            {
                "code": "llm_map_augmented_from_candidates",
                "message": f"LLM 地图遗漏 {candidate_supplement_count} 个可校验候选文书，已由后端 OCR 行号候选补全；补全文书只作为地图依据，不直接生成质控结论。",
            }
        )

    raw_docs = _dedupe_dicts(sorted(raw_docs, key=_stable_doc_sort_key), ("doc_type", "title", "start_page", "start_line"))
    docs: list[dict[str, Any]] = []
    doc_warnings: list[dict[str, Any]] = []
    source_doc_id_map: dict[str, str] = {}
    for index, item in enumerate(raw_docs):
        doc, warning = _document_from_llm_item(
            item,
            index=index,
            section_schema=section_schema,
            line_index=line_index,
            full_ocr_text=full_ocr_text,
        )
        docs.append(doc)
        raw_source_id = str(item.get("doc_id") or "").strip()
        if raw_source_id:
            source_doc_id_map[raw_source_id] = doc["doc_id"]
        source_doc_id_map[doc["doc_id"]] = doc["doc_id"]
        if warning:
            doc_warnings.append(warning)
    warnings.extend(doc_warnings)

    validated_docs = [doc for doc in docs if (doc.get("classification") or {}).get("status") == "present"]
    if not validated_docs:
        raise ValueError("llm_map_no_validated_documents")
    validation_failures = len([doc for doc in docs if (doc.get("classification") or {}).get("status") != "present"])
    if len(docs) >= 3 and validation_failures / max(1, len(docs)) > 0.65:
        raise ValueError("llm_map_too_many_quote_validation_failures")

    fact_docs = _fact_extractor_documents(validated_docs, line_index)
    raw_extracted, raw_qc_ready, raw_timeline, fact_features, fact_warnings, fact_stats = _extract_fact_layer_with_llm(
        client=client,
        case_id=case_id,
        run_id=run_id,
        docs=fact_docs,
    )
    raw_candidate_facts = _scope_candidate_fact_items(_candidate_fact_items(line_index), validated_docs)
    raw_extracted.extend(raw_candidate_facts)
    raw_qc_ready.extend(raw_candidate_facts)
    raw_extracted = _dedupe_dicts(raw_extracted, ("fact_key", "page", "line", "evidence_quote"))
    raw_qc_ready = _dedupe_dicts(raw_qc_ready, ("fact_key", "page", "line", "evidence_quote"))
    raw_timeline = _dedupe_dicts(raw_timeline, ("event_key", "page", "line", "evidence_quote"))
    warnings.extend(fact_warnings)

    extracted_facts: list[dict[str, Any]] = []
    qc_ready_facts: list[dict[str, Any]] = []
    timeline: list[dict[str, Any]] = []
    doc_text_by_id = {str(doc.get("doc_id") or ""): _doc_text_with_line_ids(doc, line_index, max_chars=20000) for doc in docs}
    for item in raw_extracted:
        fact, warning = _fact_from_llm_item(
            item,
            kind="extracted_fact",
            full_ocr_text=full_ocr_text,
            doc_text_by_id=doc_text_by_id,
            doc_id_map=source_doc_id_map,
        )
        extracted_facts.append(fact)
        if warning:
            warnings.append(warning)
    for item in raw_qc_ready:
        fact, warning = _fact_from_llm_item(
            item,
            kind="qc_ready_fact",
            full_ocr_text=full_ocr_text,
            doc_text_by_id=doc_text_by_id,
            doc_id_map=source_doc_id_map,
        )
        qc_ready_facts.append(fact)
        if warning:
            warnings.append(warning)
    for item in raw_timeline:
        fact, warning = _fact_from_llm_item(
            item,
            kind="timeline",
            full_ocr_text=full_ocr_text,
            doc_text_by_id=doc_text_by_id,
            doc_id_map=source_doc_id_map,
        )
        timeline.append(fact)
        if warning:
            warnings.append(warning)

    derived_features = derive_possible_case_features(full_ocr_text, docs)
    possible_case_features = _merge_features(derived_features, *fact_features)
    inventory = _inventory_from_documents(
        section_schema=section_schema,
        docs=docs,
        all_text=full_ocr_text,
        title_signal_text=title_signal_text,
        warnings=warnings,
    )
    counts = {
        "documents": len(docs),
        "inventory_present": sum(1 for item in inventory if item.get("status") == "present"),
        "inventory_absent": sum(1 for item in inventory if item.get("status") == "absent"),
        "inventory_uncertain": sum(1 for item in inventory if item.get("status") == "uncertain"),
        "validated_documents": len(validated_docs),
        "validated_qc_ready_facts": sum(1 for item in qc_ready_facts if item.get("validation_status") == "validated"),
    }
    stats = {
        "source": map_source,
        "llm_calls": llm_calls,
        "llm_elapsed_ms": llm_elapsed_ms,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "windows": len(windows),
        "candidate_hints": len(all_candidate_hints),
        "candidate_repair_used": map_source == "llm_candidate_repair",
        "candidate_augmented_used": map_source == "llm_candidate_augmented",
        "candidate_supplement_count": candidate_supplement_count,
        "cover_sheet_page1_fallback_used": cover_sheet_page1_fallback_used,
        "llm_meta": llm_meta,
        "quote_validation_failures": validation_failures,
        **fact_stats,
        "deterministic_fact_candidates": len(raw_candidate_facts),
    }
    normalization_debug = _build_normalization_debug(line_index, all_candidate_hints)
    medical_record_map = {
        "schema_version": "chart_qc_0603_medical_record_map_v1",
        "case_id": case_id,
        "case_version": int(case_version or 1),
        "source_run_id": run_id,
        "source": map_source,
        "section_schema_hash": section_schema_hash,
        "contract_id": CHART_QC_0603_CONTRACT_ID,
        "generated_at": utc_now_iso(),
        "counts": counts,
        "documents": docs,
        "document_inventory": inventory,
        "possible_case_features": possible_case_features,
        "case_features": _merge_features(possible_case_features, *fact_features),
        "extracted_facts": extracted_facts,
        "qc_ready_facts": qc_ready_facts,
        "timeline": timeline,
        "normalization_debug": normalization_debug,
        "scan_summary": {
            "sections_found": len(docs),
            "total_chars": int(line_index.get("total_chars") or len(full_ocr_text)),
            "total_pages": int(line_index.get("total_pages") or 0),
            "total_lines": int(line_index.get("total_lines") or 0),
            "classifier_backend_used": "llm_first_map_builder",
        },
        "generation_stats": stats,
    }
    return medical_record_map, warnings, stats


def derive_possible_case_features(text: str, docs: list[dict[str, Any]]) -> dict[str, Any]:
    compact = _norm_text(text)
    labels = {_norm_text(doc.get("section_type")) for doc in docs}

    def has_any(values: list[str]) -> bool:
        return any(_norm_text(value) in compact for value in values if _norm_text(value))

    return {
        "has_surgery": has_any(["手术记录", "手术名称", "术前讨论", "手术安全核查"]) or "手术记录" in labels,
        "has_anesthesia": has_any(["麻醉记录", "麻醉方法", "麻醉术前访视", "麻醉术后访视"]) or "麻醉记录" in labels,
        "has_death": has_any(["死亡记录", "死亡病例讨论", "死亡时间", "死亡原因"]) or "死亡记录" in labels,
        "has_transfusion": has_any(["输血记录", "输血记录单", "输血治疗", "输血医嘱", "输注红细胞", "输注血浆", "悬浮红细胞", "血浆输注", "输血反应"]),
        "has_consultation": has_any(["会诊记录", "会诊申请", "会诊意见"]) or "会诊记录" in labels,
        "has_rescue": has_any(["抢救记录", "抢救时间", "抢救过程", "抢救医嘱"]) or "抢救记录" in labels,
        "has_critical_notice": has_any(["病危通知书", "病重通知书", "病危", "病重"]),
    }
