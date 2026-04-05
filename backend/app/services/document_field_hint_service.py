from __future__ import annotations

import re
from datetime import datetime
from typing import Any

_LINE_LABEL_VALUE_RE = re.compile(
    r"(?P<label>[A-Za-z0-9\u4e00-\u9fff（）()、/·\-ⅠⅡⅢⅣⅤ ]{1,40})[：:]\s*"
    r"(?P<value>.*?)(?=(?:[A-Za-z\u4e00-\u9fffⅠⅡⅢⅣⅤ][A-Za-z0-9\u4e00-\u9fff（）()、/·\-ⅠⅡⅢⅣⅤ]{0,19}[：:])|$)"
)
_BRACKET_TEXT_RE = re.compile(r"[（(]([^()（）]+)[)）]")
_DATETIME_RE = re.compile(
    r"(?P<year>\d{4})[-/年\.](?P<month>\d{1,2})[-/月\.](?P<day>\d{1,2})(?:日)?"
    r"(?:\s*(?P<hour>\d{1,2})[:：时](?P<minute>\d{1,2}))?"
)
_INVALID_PLACEHOLDERS = {"-", "/", "／", "\\", "--", "—", "——", "空", "未填", "待补"}
def _compact_text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _normalize_label(value: Any) -> str:
    text = _compact_text(value)
    if not text:
        return ""
    return (
        text.replace("（", "(")
        .replace("）", ")")
        .replace("：", ":")
        .replace(" ", "")
        .strip(":")
    )


def _extract_label_index(text: str) -> dict[str, list[dict[str, str]]]:
    registry: dict[str, list[dict[str, str]]] = {}
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or "：" not in line and ":" not in line:
            continue
        for match in _LINE_LABEL_VALUE_RE.finditer(line):
            raw_label = _compact_text(match.group("label"))
            if " " in raw_label:
                raw_label = raw_label.split(" ")[-1]
            raw_value = _compact_text(match.group("value"))
            normalized = _normalize_label(raw_label)
            if not normalized:
                continue
            registry.setdefault(normalized, []).append(
                {
                    "label": raw_label,
                    "value": raw_value,
                    "evidence": _compact_text(f"{raw_label}：{raw_value}")[:80],
                }
            )
    return registry


def _generic_field_aliases(field_name: str) -> list[str]:
    raw = _compact_text(field_name)
    if not raw:
        return []
    aliases: list[str] = [raw]
    aliases.extend(_compact_text(item) for item in _BRACKET_TEXT_RE.findall(raw))
    base = _compact_text(_BRACKET_TEXT_RE.sub("", raw))
    if base:
        aliases.append(base)
    for token in re.split(r"[、/]", base):
        token = _compact_text(token)
        if token:
            aliases.append(token)
    normalized: list[str] = []
    seen: set[str] = set()
    for alias in aliases:
        key = _normalize_label(alias)
        if not key or key in seen:
            continue
        seen.add(key)
        normalized.append(alias)
    return normalized


def _field_aliases(field_name: str, item_id: str) -> list[str]:
    aliases = _generic_field_aliases(field_name)
    if item_id == "CF-11":
        aliases.extend(["出院时间", "出院日期", "出院日期时间"])
    elif item_id == "CF-35":
        aliases.extend(["I助", "第一助手"])
    elif item_id == "CF-39":
        aliases.extend(["麻醉医师", "麻醉医生"])
    elif item_id == "CF-40":
        aliases.extend(["过敏药物", "药物过敏", "过敏史"])
    elif item_id == "CF-50":
        aliases.extend(["护理等级天数", "特级护理天数", "一级护理天数", "二级护理天数", "三级护理天数"])
    elif item_id == "CF-51":
        aliases.extend(["抢救次数", "成功次数", "抢救成功次数"])

    merged: list[str] = []
    seen: set[str] = set()
    for alias in aliases:
        normalized = _normalize_label(alias)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        merged.append(alias)
    return merged


def _lookup_entries(label_index: dict[str, list[dict[str, str]]], aliases: list[str]) -> list[dict[str, str]]:
    matched: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for alias in aliases:
        normalized = _normalize_label(alias)
        for entry in label_index.get(normalized, []):
            key = (str(entry.get("label") or ""), str(entry.get("value") or ""))
            if key in seen:
                continue
            seen.add(key)
            matched.append(dict(entry))
    return matched


def _evidence(value: str, *, max_chars: int = 20) -> str:
    compacted = _compact_text(value)
    return compacted[:max_chars]


def _build_hint(
    item: dict[str, Any],
    *,
    suggested_result: str,
    confidence: str,
    reason: str,
    evidence: str = "",
    notes: list[str] | None = None,
    observed_labels: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "item_id": str(item.get("id") or "").strip(),
        "field": str(item.get("field") or "").strip(),
        "rule_ref": str(item.get("rule_ref") or "").strip(),
        "suggested_result": suggested_result,
        "confidence": confidence,
        "reason": reason,
        "evidence": _evidence(evidence),
        "notes": list(notes or []),
        "observed_labels": [label for label in (observed_labels or []) if label],
    }


def _parse_datetime(value: str) -> datetime | None:
    match = _DATETIME_RE.search(value or "")
    if not match:
        return None
    try:
        hour = int(match.group("hour") or 0)
        minute = int(match.group("minute") or 0)
        return datetime(
            int(match.group("year")),
            int(match.group("month")),
            int(match.group("day")),
            hour,
            minute,
        )
    except ValueError:
        return None


def _is_placeholder(value: str) -> bool:
    normalized = _compact_text(value)
    return normalized in _INVALID_PLACEHOLDERS


def _has_time_component(value: str) -> bool:
    match = _DATETIME_RE.search(value or "")
    return bool(match and match.group("hour") is not None and match.group("minute") is not None)


def _has_surgery_context(text: str, label_index: dict[str, list[dict[str, str]]]) -> bool:
    context_tokens = [
        "手术/操作名称",
        "手术名称",
        "操作名称",
        "手术名称1",
        "麻醉方式",
        "手术日期",
        "内镜",
        "支气管镜",
    ]
    normalized_keys = set(label_index.keys())
    for token in context_tokens:
        if _normalize_label(token) in normalized_keys:
            entries = label_index.get(_normalize_label(token), [])
            if any(_compact_text(entry.get("value")) for entry in entries):
                return True
    compacted = _compact_text(text)
    return any(token in compacted for token in ("手术", "操作", "内镜", "麻醉"))


def _analyze_cf11(
    item: dict[str, Any],
    label_index: dict[str, list[dict[str, str]]],
) -> dict[str, Any]:
    discharge_entries = _lookup_entries(label_index, _field_aliases(str(item.get("field") or ""), "CF-11"))
    admission_entries = _lookup_entries(label_index, ["入院时间", "入院日期"])
    observed_labels = [entry.get("label", "") for entry in discharge_entries]

    if discharge_entries:
        discharge_value = _compact_text(discharge_entries[0].get("value"))
        evidence = discharge_entries[0].get("evidence", "")
        if not discharge_value:
            return _build_hint(
                item,
                suggested_result="fail",
                confidence="high",
                reason="empty_value",
                evidence=evidence,
                notes=["字段已出现但值为空。"],
                observed_labels=observed_labels,
            )
        if _is_placeholder(discharge_value):
            return _build_hint(
                item,
                suggested_result="fail",
                confidence="high",
                reason="invalid_placeholder",
                evidence=evidence,
                notes=["出院时间使用了占位符。"],
                observed_labels=observed_labels,
            )
        if not _has_time_component(discharge_value):
            return _build_hint(
                item,
                suggested_result="fail",
                confidence="high",
                reason="missing_time_component",
                evidence=evidence,
                notes=["时间字段缺少时分。"],
                observed_labels=observed_labels,
            )

        discharge_dt = _parse_datetime(discharge_value)
        admission_dt = _parse_datetime(_compact_text(admission_entries[0].get("value"))) if admission_entries else None
        if discharge_dt and admission_dt and discharge_dt <= admission_dt:
            return _build_hint(
                item,
                suggested_result="fail",
                confidence="high",
                reason="time_order_invalid",
                evidence=evidence,
                notes=["出院时间不晚于入院时间。"],
                observed_labels=observed_labels,
            )
        return _build_hint(
            item,
            suggested_result="pass",
            confidence="medium",
            reason="value_present",
            evidence=evidence,
            notes=["字段值存在且时间格式可解析。"],
            observed_labels=observed_labels,
        )

    return _build_hint(
        item,
        suggested_result="review",
        confidence="medium",
        reason="field_not_found",
        notes=["全文未命中明确的出院时间标签，建议人工复核。"],
    )


def _analyze_missing_if_surgery(
    item: dict[str, Any],
    label_index: dict[str, list[dict[str, str]]],
    *,
    item_id: str,
    section_text: str,
) -> dict[str, Any]:
    entries = _lookup_entries(label_index, _field_aliases(str(item.get("field") or ""), item_id))
    observed_labels = [entry.get("label", "") for entry in entries]
    if entries:
        value = _compact_text(entries[0].get("value"))
        evidence = entries[0].get("evidence", "")
        if not value:
            return _build_hint(
                item,
                suggested_result="fail",
                confidence="high",
                reason="empty_value",
                evidence=evidence,
                notes=["字段已出现但为空。"],
                observed_labels=observed_labels,
            )
        if _is_placeholder(value):
            return _build_hint(
                item,
                suggested_result="fail",
                confidence="high",
                reason="invalid_placeholder",
                evidence=evidence,
                notes=["字段已出现，但使用了占位符。"],
                observed_labels=observed_labels,
            )
        return _build_hint(
            item,
            suggested_result="pass",
            confidence="medium",
            reason="value_present",
            evidence=evidence,
            observed_labels=observed_labels,
        )

    if _has_surgery_context(section_text, label_index):
        return _build_hint(
            item,
            suggested_result="review",
            confidence="medium",
            reason="field_not_found_with_surgery_context",
            notes=["检测到手术/操作上下文，但未命中明确字段标签。"],
        )
    return _build_hint(
        item,
        suggested_result="review",
        confidence="low",
        reason="field_not_found",
        notes=["当前 section 未检测到稳定的手术字段上下文。"],
    )


def _analyze_cf40(
    item: dict[str, Any],
    label_index: dict[str, list[dict[str, str]]],
) -> dict[str, Any]:
    entries = _lookup_entries(label_index, _field_aliases(str(item.get("field") or ""), "CF-40"))
    observed_labels = [entry.get("label", "") for entry in entries]
    if not entries:
        return _build_hint(
            item,
            suggested_result="review",
            confidence="medium",
            reason="field_not_found",
            notes=["未命中过敏药物字段，建议人工复核。"],
        )
    value = _compact_text(entries[0].get("value"))
    evidence = entries[0].get("evidence", "")
    if not value:
        return _build_hint(
            item,
            suggested_result="fail",
            confidence="high",
            reason="empty_value",
            evidence=evidence,
            notes=["过敏药物字段为空。"],
            observed_labels=observed_labels,
        )
    if _is_placeholder(value):
        return _build_hint(
            item,
            suggested_result="fail",
            confidence="high",
            reason="invalid_placeholder",
            evidence=evidence,
            notes=["过敏药物字段使用了 '-' 或 '/' 等占位符。"],
            observed_labels=observed_labels,
        )
    return _build_hint(
        item,
        suggested_result="pass",
        confidence="medium",
        reason="value_present",
        evidence=evidence,
        observed_labels=observed_labels,
    )


def _analyze_cf50(
    item: dict[str, Any],
    label_index: dict[str, list[dict[str, str]]],
) -> dict[str, Any]:
    labels = ["特级护理天数", "一级护理天数", "二级护理天数", "三级护理天数"]
    matched_entries = []
    for label in labels:
        matched_entries.extend(_lookup_entries(label_index, [label]))
    observed_labels = [entry.get("label", "") for entry in matched_entries]
    if not matched_entries:
        return _build_hint(
            item,
            suggested_result="review",
            confidence="medium",
            reason="care_day_labels_not_found",
            notes=["未命中护理等级天数字段。"],
        )
    values = [_compact_text(entry.get("value")) for entry in matched_entries]
    if all(not value for value in values):
        evidence = " ".join(str(entry.get("evidence") or "") for entry in matched_entries)
        return _build_hint(
            item,
            suggested_result="fail",
            confidence="high",
            reason="all_care_days_empty",
            evidence=evidence,
            notes=["护理等级天数标签存在，但全部为空。"],
            observed_labels=observed_labels,
        )
    return _build_hint(
        item,
        suggested_result="pass",
        confidence="medium",
        reason="care_days_present",
        evidence=" ".join(str(entry.get("evidence") or "") for entry in matched_entries),
        observed_labels=observed_labels,
    )


def _analyze_cf51(
    item: dict[str, Any],
    label_index: dict[str, list[dict[str, str]]],
) -> dict[str, Any]:
    rescue_entries = _lookup_entries(label_index, ["抢救次数"])
    success_entries = _lookup_entries(label_index, ["成功次数", "抢救成功次数"])
    observed_labels = [entry.get("label", "") for entry in rescue_entries + success_entries]
    if not rescue_entries and not success_entries:
        return _build_hint(
            item,
            suggested_result="review",
            confidence="medium",
            reason="rescue_labels_not_found",
            notes=["未命中抢救次数/成功次数字段。"],
        )
    rescue_value = _compact_text(rescue_entries[0].get("value")) if rescue_entries else ""
    success_value = _compact_text(success_entries[0].get("value")) if success_entries else ""
    evidence = " ".join(
        str(entry.get("evidence") or "")
        for entry in (rescue_entries[:1] + success_entries[:1])
    )
    if not rescue_value and not success_value:
        return _build_hint(
            item,
            suggested_result="fail",
            confidence="high",
            reason="rescue_counts_empty",
            evidence=evidence,
            notes=["抢救次数与成功次数同时为空。"],
            observed_labels=observed_labels,
        )
    try:
        rescue_number = int(rescue_value) if rescue_value else None
        success_number = int(success_value) if success_value else None
    except ValueError:
        rescue_number = None
        success_number = None
    if (
        rescue_number is not None
        and success_number is not None
        and success_number > rescue_number
    ):
        return _build_hint(
            item,
            suggested_result="fail",
            confidence="high",
            reason="success_count_exceeds_total",
            evidence=evidence,
            notes=["抢救成功次数大于抢救次数。"],
            observed_labels=observed_labels,
        )
    return _build_hint(
        item,
        suggested_result="pass" if rescue_value or success_value else "review",
        confidence="medium",
        reason="rescue_counts_present" if rescue_value or success_value else "partial_counts_missing",
        evidence=evidence,
        observed_labels=observed_labels,
    )


def _analyze_generic_item(
    item: dict[str, Any],
    label_index: dict[str, list[dict[str, str]]],
) -> dict[str, Any]:
    aliases = _field_aliases(str(item.get("field") or ""), str(item.get("id") or ""))
    entries = _lookup_entries(label_index, aliases)
    observed_labels = [entry.get("label", "") for entry in entries]
    if not entries:
        return _build_hint(
            item,
            suggested_result="review",
            confidence="low",
            reason="field_not_found",
            notes=["当前规则没有稳定命中字段标签。"],
        )
    value = _compact_text(entries[0].get("value"))
    evidence = entries[0].get("evidence", "")
    if not value:
        return _build_hint(
            item,
            suggested_result="review",
            confidence="medium",
            reason="empty_value",
            evidence=evidence,
            observed_labels=observed_labels,
        )
    if _is_placeholder(value):
        return _build_hint(
            item,
            suggested_result="review",
            confidence="medium",
            reason="placeholder_value",
            evidence=evidence,
            observed_labels=observed_labels,
        )
    return _build_hint(
        item,
        suggested_result="pass",
        confidence="low",
        reason="value_present",
        evidence=evidence,
        observed_labels=observed_labels,
    )


def _build_item_hint(
    item: dict[str, Any],
    *,
    label_index: dict[str, list[dict[str, str]]],
    section_text: str,
) -> dict[str, Any]:
    item_id = str(item.get("id") or "").strip()
    if item_id == "CF-11":
        return _analyze_cf11(item, label_index)
    if item_id == "CF-35":
        return _analyze_missing_if_surgery(item, label_index, item_id=item_id, section_text=section_text)
    if item_id == "CF-39":
        return _analyze_missing_if_surgery(item, label_index, item_id=item_id, section_text=section_text)
    if item_id == "CF-40":
        return _analyze_cf40(item, label_index)
    if item_id == "CF-50":
        return _analyze_cf50(item, label_index)
    if item_id == "CF-51":
        return _analyze_cf51(item, label_index)
    return _analyze_generic_item(item, label_index)


def build_document_field_check_summary(
    *,
    section_files: list[dict[str, Any]],
) -> dict[str, Any]:
    sections: list[dict[str, Any]] = []
    fail_suggestions = 0
    review_suggestions = 0
    pass_suggestions = 0

    for section in section_files:
        checklist = section.get("checklist")
        if not isinstance(checklist, dict):
            continue
        section_text = str(section.get("text") or "")
        label_index = _extract_label_index(section_text)
        field_hints: list[dict[str, Any]] = []
        for item in checklist.get("items") or []:
            if not isinstance(item, dict) or not str(item.get("id") or "").strip():
                continue
            hint = _build_item_hint(item, label_index=label_index, section_text=section_text)
            field_hints.append(hint)
            suggested = str(hint.get("suggested_result") or "")
            if suggested == "fail":
                fail_suggestions += 1
            elif suggested == "review":
                review_suggestions += 1
            elif suggested == "pass":
                pass_suggestions += 1

        sections.append(
            {
                "section_index": int(section.get("index") or 0),
                "section_type": str(section.get("section_type") or ""),
                "instance_name": str(section.get("instance_name") or ""),
                "hint_count": len(field_hints),
                "high_confidence_fail_ids": [
                    str(hint.get("item_id") or "")
                    for hint in field_hints
                    if hint.get("suggested_result") == "fail" and hint.get("confidence") == "high"
                ],
                "field_hints": field_hints,
            }
        )

    return {
        "schema_version": "field_check_summary_v1",
        "suggested_fail_item_ids": sorted(
            {
                str(hint.get("item_id") or "")
                for section in sections
                for hint in (section.get("field_hints") or [])
                if hint.get("suggested_result") == "fail"
                and hint.get("confidence") == "high"
            }
        ),
        "sections": sections,
        "summary": {
            "sections_with_hints": len(sections),
            "fail_suggestions": fail_suggestions,
            "review_suggestions": review_suggestions,
            "pass_suggestions": pass_suggestions,
        },
    }
