from __future__ import annotations

import re
from typing import Any

from app.core.database import dumps_json, execute, fetch_one, loads_json, utc_now_iso


CHART_QC_0603_CONTRACT_ID = "chart_qc_0603_v1"
CHART_QC_0603_RESULT_SCHEMA_VERSION = "chart_qc_0603_v1"
CHART_QC_0603_REVIEW_TYPE = "chart_qc_case_review"

MAP_STATUSES = {"building", "ready", "failed"}

CORE_REQUIRED_DOC_LABELS = {"病案首页", "入院记录", "出院记录"}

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

        aliases = list(definition.get("keywords") or []) + LABEL_ALIASES.get(label, [])
        suspected = _contains_any(all_text, aliases)
        if suspected:
            status = "uncertain"
            confidence = "low"
            reason = "全文出现疑似该文书的锚词，但标题切分未稳定命中。"
        elif label in CORE_REQUIRED_DOC_LABELS and not warnings:
            status = "absent"
            confidence = "high"
            reason = "核心必需文书未被识别，且未发现解析告警或疑似锚词。"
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
    }
