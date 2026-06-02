from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from typing import Any


_DATETIME_RE = re.compile(
    r"(?P<date>20\d{2}\s*(?:[-/.年]\s*)\d{1,2}\s*(?:[-/.月]\s*)\d{1,2}\s*日?)"
    r"\s*(?P<time>\d{1,2}\s*(?:[:：时])\s*\d{1,2}\s*分?)?"
)
_TIME_RE = re.compile(r"(?P<hour>\d{1,2})\s*(?:[:：时])\s*(?P<minute>\d{1,2})\s*分?")
_PROGRESS_TEMPLATE_HEADER_LABELS = ("患者姓名", "姓名", "科室", "床号", "住院号", "性别", "年龄")
_PROGRESS_TEMPLATE_TITLE_LINES = {
    "病程记录",
    "日常病程记录",
    "首次病程记录",
    "聊城市人民医院东昌府院区",
    "聊城市东昌府人民医院",
}


def resolve_chart_qc_0519_checkpoint(
    *,
    unit: dict[str, Any],
    checkpoint: dict[str, Any],
    section_files: list[dict[str, Any]],
    role_map: dict[str, list[str]],
    state: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Resolve narrowly-scoped 0519 checkpoints with deterministic extractors."""
    unit_id = str(unit.get("unit_id") or "").strip()
    if not unit_id.startswith("chart_qc_0519_unit_"):
        return None
    checkpoint_id = str(checkpoint.get("id") or checkpoint.get("checkpoint_id") or "").strip()
    if checkpoint_id == "1.10.2":
        return _resolve_consultation_timing(checkpoint, section_files, role_map)
    if checkpoint_id == "2.6.1":
        return _resolve_death_discussion_timing(checkpoint, section_files, role_map)
    if checkpoint_id == "3.2.2":
        return _resolve_progress_similarity(checkpoint, section_files, role_map)
    if checkpoint_id == "3.3.1":
        return _resolve_cover_sheet_fields(checkpoint, section_files, role_map, state)
    return None


def _result(
    *,
    checkpoint: dict[str, Any],
    result: str,
    reasoning: str,
    source: str,
    recommendation: str = "",
    confidence: float | None = None,
    missing_required_inputs: list[str] | None = None,
    evidence: str = "",
) -> dict[str, Any]:
    if confidence is None:
        confidence = 0.82 if result == "pass" else 0.72 if result == "fail" else 0.45
    return {
        "id": str(checkpoint.get("id") or checkpoint.get("checkpoint_id") or ""),
        "result": result,
        "reasoning": reasoning,
        "recommendation": recommendation,
        "source": source,
        "confidence": confidence,
        "missing_required_inputs": list(missing_required_inputs or []),
        "evidence": evidence,
    }


def _extraction_gap(
    *,
    checkpoint: dict[str, Any],
    reason: str,
    expected_sources: list[str],
    actual_sources: list[str],
) -> dict[str, Any]:
    checkpoint_id = str(checkpoint.get("id") or checkpoint.get("checkpoint_id") or "")
    reasoning = (
        "结论：[insufficient_info] 系统抽取缺口，暂不能自动完成该质控项。\n"
        f"病历具体情况：自动抽取未取得必要字段：{reason}。\n"
        f"期望来源：{'、'.join(expected_sources) or '未配置'}。\n"
        f"实际来源：{'、'.join(actual_sources) or '未识别到对应文书'}。"
    )
    return _result(
        checkpoint=checkpoint,
        result="insufficient_info",
        reasoning=reasoning,
        source="deterministic_0519_extraction_gap",
        recommendation="请复核 OCR/文书识别或补充结构化字段抽取规则。",
        missing_required_inputs=[f"extraction_gap:{checkpoint_id}:{reason}"],
    )


def _section_id(section: dict[str, Any], index: int) -> str:
    return f"{section.get('section_type') or 'section'}#{section.get('index', index)}"


def _sections_by_roles(
    section_files: list[dict[str, Any]],
    role_map: dict[str, list[str]],
    wanted_roles: set[str],
) -> list[tuple[int, dict[str, Any]]]:
    wanted_types = {
        str(section_type)
        for section_type, roles in role_map.items()
        if wanted_roles & {str(role) for role in roles}
    }
    return [
        (index, section)
        for index, section in enumerate(section_files)
        if isinstance(section, dict)
        and str(section.get("text") or "").strip()
        and str(section.get("section_type") or "") in wanted_types
    ]


def _quote_around(text: str, start: int, end: int, *, radius: int = 24) -> str:
    return re.sub(r"\s+", " ", text[max(0, start - radius): min(len(text), end + radius)]).strip()


def _parse_date_text(value: str) -> date | None:
    match = re.search(r"(20\d{2})\D+(\d{1,2})\D+(\d{1,2})", value)
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _parse_datetime_parts(value: str, *, default_date: date | None = None) -> datetime | None:
    date_match = _DATETIME_RE.search(value)
    parsed_date = _parse_date_text(date_match.group("date")) if date_match else default_date
    time_match = _TIME_RE.search(value)
    if parsed_date is None or time_match is None:
        return None
    hour = int(time_match.group("hour"))
    minute = int(time_match.group("minute"))
    try:
        return datetime(parsed_date.year, parsed_date.month, parsed_date.day, hour, minute)
    except ValueError:
        return None


def _value_has_date(value: str) -> bool:
    return _parse_date_text(value) is not None


def _datetime_to_text(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M") if value else ""


def _extract_datetime_after_labels(
    text: str,
    labels: tuple[str, ...],
    *,
    default_date: date | None = None,
) -> dict[str, Any] | None:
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
        return {
            "value": parsed,
            "quote": _quote_around(text, match.start(), match.end()),
            "label": label,
        }
    return None


def _extract_time_text_after_labels(text: str, labels: tuple[str, ...]) -> dict[str, Any] | None:
    for label in labels:
        pattern = re.compile(
            re.escape(label)
            + r"\s*[:：]?\s*"
            + r"(?P<value>(?:20\d{2}\D+\d{1,2}\D+\d{1,2}\D*)?\s*\d{1,2}\s*(?:[:：时])\s*\d{1,2}\s*分?)"
        )
        match = pattern.search(text)
        if match:
            return {
                "value": match.group("value"),
                "quote": _quote_around(text, match.start(), match.end()),
                "label": label,
            }
    return None


def _extract_first_datetime(text: str, *, default_date: date | None = None) -> dict[str, Any] | None:
    for match in _DATETIME_RE.finditer(text):
        parsed = _parse_datetime_parts(match.group(0), default_date=default_date)
        if parsed is None:
            continue
        return {
            "value": parsed,
            "quote": _quote_around(text, match.start(), match.end()),
            "label": "first_datetime",
        }
    if default_date is not None:
        match = _TIME_RE.search(text)
        if match:
            parsed = _parse_datetime_parts(match.group(0), default_date=default_date)
            if parsed is not None:
                return {
                    "value": parsed,
                    "quote": _quote_around(text, match.start(), match.end()),
                    "label": "first_time",
                }
    return None


def _consultation_type(text: str) -> str:
    compact = re.sub(r"\s+", "", text)
    if "急会诊" in compact or "急诊会诊" in compact or "紧急会诊" in compact:
        return "急会诊"
    if "普通会诊" in compact:
        return "普通会诊"
    return "普通会诊"


def _extract_department_after_labels(text: str, labels: tuple[str, ...]) -> str:
    for label in labels:
        pattern = re.compile(re.escape(label) + r"\s*[:：]?\s*(?P<value>[^\n\r<，,；;。]{1,30})")
        match = pattern.search(text)
        if not match:
            continue
        value = re.sub(r"\s+", "", match.group("value")).strip(" ：:，,")
        if value:
            return value
    return ""


def _consultation_pair_key(entry: dict[str, Any], *, requested: bool) -> str:
    keys = ("requested_department", "consultation_department") if requested else ("consultation_department",)
    for key in keys:
        value = re.sub(r"\s+", "", str(entry.get(key) or "")).strip()
        if value:
            return value
    return ""


def _can_pair_consultation_entries(previous: dict[str, Any], entry: dict[str, Any]) -> bool:
    previous_key = _consultation_pair_key(previous, requested=True)
    entry_key = _consultation_pair_key(entry, requested=False)
    return not previous_key or not entry_key or previous_key == entry_key


def _merge_split_consultation_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for entry in entries:
        if (
            merged
            and not entry.get("request_time")
            and merged[-1].get("request_time")
            and (entry.get("arrival_time") or entry.get("record_time") or entry.get("arrival_raw") or entry.get("record_raw"))
            and _can_pair_consultation_entries(merged[-1], entry)
        ):
            previous = dict(merged.pop())
            request_time = previous.get("request_time")
            default_date = request_time.date() if isinstance(request_time, datetime) else None
            if default_date is not None:
                if not entry.get("arrival_time") and entry.get("arrival_raw"):
                    entry["arrival_time"] = _parse_datetime_parts(str(entry["arrival_raw"]), default_date=default_date)
                if not entry.get("record_time") and entry.get("record_raw"):
                    entry["record_time"] = _parse_datetime_parts(str(entry["record_raw"]), default_date=default_date)
            previous["section_ids"] = list(dict.fromkeys([*previous.get("section_ids", []), *entry.get("section_ids", [])]))
            for key in ("arrival_time", "arrival_quote", "record_time", "record_quote"):
                if entry.get(key) and not previous.get(key):
                    previous[key] = entry[key]
            for key in ("arrival_date_inferred", "record_date_inferred", "consultation_department"):
                if entry.get(key) and not previous.get(key):
                    previous[key] = entry[key]
            previous["pairing_trace"] = "paired_adjacent_application_and_opinion_sections"
            merged.append(previous)
            continue
        entry.setdefault("pairing_trace", "single_section")
        merged.append(entry)
    return merged


def _resolve_consultation_timing(
    checkpoint: dict[str, Any],
    section_files: list[dict[str, Any]],
    role_map: dict[str, list[str]],
) -> dict[str, Any] | None:
    sections = _sections_by_roles(section_files, role_map, {"consultation_note"})
    if not sections:
        return None

    entries: list[dict[str, Any]] = []
    for index, section in sections:
        text = str(section.get("text") or "")
        request = _extract_datetime_after_labels(
            text,
            ("申请时间", "申请日期", "会诊申请时间", "会诊请求发出时间", "请求时间", "申请会诊时间"),
        )
        default_date = request["value"].date() if request else None
        arrival = _extract_datetime_after_labels(
            text,
            ("急会诊到达时间", "会诊到达时间", "到达时间", "到位时间"),
            default_date=default_date,
        )
        arrival_raw = _extract_time_text_after_labels(
            text,
            ("急会诊到达时间", "会诊到达时间", "到达时间", "到位时间"),
        )
        record = _extract_datetime_after_labels(
            text,
            ("记录时间", "完成时间", "会诊意见时间", "书写时间", "会诊时间"),
            default_date=default_date,
        )
        record_raw = _extract_time_text_after_labels(
            text,
            ("记录时间", "完成时间", "会诊意见时间", "书写时间", "会诊时间"),
        )
        requested_department = _extract_department_after_labels(
            text,
            ("邀请会诊科室", "邀请科室", "请会诊科室"),
        )
        consultation_department = _extract_department_after_labels(
            text,
            ("会诊科室",),
        )
        entries.append(
            {
                "consultation_type": _consultation_type(text),
                "request_time": request["value"] if request else None,
                "request_quote": request["quote"] if request else "",
                "arrival_time": arrival["value"] if arrival else None,
                "arrival_quote": arrival["quote"] if arrival else arrival_raw["quote"] if arrival_raw else "",
                "arrival_raw": arrival_raw["value"] if arrival_raw else "",
                "arrival_date_inferred": bool(arrival_raw and not _value_has_date(str(arrival_raw.get("value") or ""))),
                "record_time": record["value"] if record else None,
                "record_quote": record["quote"] if record else record_raw["quote"] if record_raw else "",
                "record_raw": record_raw["value"] if record_raw else "",
                "record_date_inferred": bool(record_raw and not _value_has_date(str(record_raw.get("value") or ""))),
                "requested_department": requested_department,
                "consultation_department": consultation_department,
                "section_ids": [_section_id(section, index)],
            }
        )

    paired = _merge_split_consultation_entries(entries)
    gaps: list[str] = []
    lines: list[str] = []
    evidence_quotes: list[str] = []
    all_pass = True
    for number, entry in enumerate(paired, start=1):
        ctype = str(entry.get("consultation_type") or "普通会诊")
        request_time = entry.get("request_time")
        target_time = (
            entry.get("arrival_time") or entry.get("record_time")
            if ctype == "急会诊"
            else entry.get("record_time")
        )
        target_date_inferred = (
            bool(entry.get("arrival_date_inferred"))
            if ctype == "急会诊" and entry.get("arrival_time")
            else bool(entry.get("record_date_inferred"))
        )
        if not isinstance(request_time, datetime):
            gaps.append(f"第{number}次会诊缺申请时间")
            continue
        if not isinstance(target_time, datetime):
            gaps.append(f"第{number}次{ctype}缺{'到达/会诊时间' if ctype == '急会诊' else '记录/完成时间'}")
            continue
        delta_minutes = (target_time - request_time).total_seconds() / 60.0
        if delta_minutes < 0 and target_date_inferred:
            target_time = target_time + timedelta(days=1)
            delta_minutes = (target_time - request_time).total_seconds() / 60.0
        limit = 10.0 if ctype == "急会诊" else 1440.0
        passed = 0 <= delta_minutes < limit if ctype == "急会诊" else 0 <= delta_minutes <= limit
        all_pass = all_pass and passed
        lines.append(
            f"第{number}次{ctype}：{_datetime_to_text(request_time)} -> {_datetime_to_text(target_time)}，"
            f"{delta_minutes:.0f} 分钟，阈值 {limit:.0f} 分钟，{'符合' if passed else '不符合'}。"
        )
        for key in ("request_quote", "arrival_quote", "record_quote"):
            if entry.get(key):
                evidence_quotes.append(str(entry[key]))

    if gaps:
        return _extraction_gap(
            checkpoint=checkpoint,
            reason="；".join(gaps),
            expected_sources=["consultation_note.request_time", "consultation_note.arrival_time", "consultation_note.record_time"],
            actual_sources=[sid for entry in paired for sid in entry.get("section_ids", [])],
        )

    result = "pass" if all_pass else "fail"
    reasoning = (
        f"结论：[{result}] 会诊时限计算完成。\n"
        f"病历具体情况：{'；'.join(lines)}\n"
        "判定依据：急会诊按到达时间-申请时间<10分钟；普通会诊按记录/完成时间-申请时间<=24小时。"
    )
    return _result(
        checkpoint=checkpoint,
        result=result,
        reasoning=reasoning,
        recommendation="" if result == "pass" else "请核查超时会诊记录并补正时限管理说明。",
        source="deterministic_0519_consultation_timing",
        evidence="；".join(evidence_quotes[:4]),
    )


def _resolve_death_discussion_timing(
    checkpoint: dict[str, Any],
    section_files: list[dict[str, Any]],
    role_map: dict[str, list[str]],
) -> dict[str, Any] | None:
    death_sections = _sections_by_roles(section_files, role_map, {"death_note"})
    discussion_sections = _sections_by_roles(section_files, role_map, {"death_discussion_note"})
    if not death_sections and not discussion_sections:
        return None
    actual_sources = [
        _section_id(section, index)
        for index, section in [*death_sections, *discussion_sections]
    ]
    if not death_sections or not discussion_sections:
        return _extraction_gap(
            checkpoint=checkpoint,
            reason="缺死亡记录或死亡病例讨论记录文书实例",
            expected_sources=["death_note", "death_discussion_note"],
            actual_sources=actual_sources,
        )
    death_text = "\n".join(str(section.get("text") or "") for _, section in death_sections)
    discussion_text = "\n".join(str(section.get("text") or "") for _, section in discussion_sections)
    death_time = (
        _extract_datetime_after_labels(death_text, ("死亡时间", "死亡于", "患者于"))
        or _extract_first_datetime(death_text)
    )
    discussion_time = (
        _extract_datetime_after_labels(discussion_text, ("讨论时间", "讨论日期", "记录时间"))
        or _extract_first_datetime(discussion_text)
    )
    gaps = []
    if not death_time:
        gaps.append("缺死亡时间")
    if not discussion_time:
        gaps.append("缺死亡病例讨论时间")
    if gaps:
        return _extraction_gap(
            checkpoint=checkpoint,
            reason="；".join(gaps),
            expected_sources=["death_note.death_time", "death_discussion_note.discussion_time"],
            actual_sources=actual_sources,
        )
    delta_days = (discussion_time["value"] - death_time["value"]).total_seconds() / 86400.0
    passed = 0 <= delta_days <= 7
    result = "pass" if passed else "fail"
    reasoning = (
        f"结论：[{result}] 死亡病例讨论时限计算完成。\n"
        f"病历具体情况：死亡时间 {_datetime_to_text(death_time['value'])}；"
        f"讨论时间 {_datetime_to_text(discussion_time['value'])}；间隔 {delta_days:.2f} 天。\n"
        "判定依据：死亡病例讨论记录时间-死亡时间<=7天。"
    )
    return _result(
        checkpoint=checkpoint,
        result=result,
        reasoning=reasoning,
        recommendation="" if result == "pass" else "请核查死亡病例讨论记录是否超过规定时限。",
        source="deterministic_0519_death_discussion_timing",
        evidence=f"{death_time['quote']}；{discussion_time['quote']}",
    )


def _normalize_progress_text(value: str) -> str:
    lines = [
        line
        for line in str(value or "").splitlines()
        if not _progress_line_is_template_header(line)
    ]
    text = "\n".join(lines)
    text = re.sub(r"20\d{2}\D+\d{1,2}\D+\d{1,2}\D*\d{0,2}\s*(?:[:：时]\s*\d{1,2}\s*分?)?", "", text)
    text = re.sub(r"医师签名[:：]?.*", "", text)
    text = re.sub(r"\s+", "", text)
    return text


def _progress_line_is_template_header(line: str) -> bool:
    compact = re.sub(r"\s+", "", str(line or "")).strip(" #＃:：")
    if not compact:
        return True
    if compact in _PROGRESS_TEMPLATE_TITLE_LINES:
        return True
    label_hits = sum(1 for label in _PROGRESS_TEMPLATE_HEADER_LABELS if label in compact)
    if label_hits >= 2:
        return True
    if label_hits == 1 and len(compact) <= 40:
        return any(compact.startswith(label) for label in _PROGRESS_TEMPLATE_HEADER_LABELS)
    return False


def _resolve_progress_similarity(
    checkpoint: dict[str, Any],
    section_files: list[dict[str, Any]],
    role_map: dict[str, list[str]],
) -> dict[str, Any] | None:
    sections = _sections_by_roles(section_files, role_map, {"initial_progress_note", "daily_progress_note"})
    if not sections:
        return None
    normalized = [
        (_section_id(section, index), _normalize_progress_text(str(section.get("text") or "")))
        for index, section in sections
    ]
    normalized = [(sid, text) for sid, text in normalized if len(text) >= 40]
    if len(normalized) < 2:
        return _result(
            checkpoint=checkpoint,
            result="pass",
            reasoning="结论：[pass] 可比较的病程记录少于两份，未触发“两次及以上病程记录内容相似度≥95%”缺陷条件。",
            source="deterministic_0519_progress_similarity",
        )
    best_pair = ("", "")
    best_ratio = 0.0
    for left_idx in range(len(normalized)):
        for right_idx in range(left_idx + 1, len(normalized)):
            ratio = SequenceMatcher(None, normalized[left_idx][1], normalized[right_idx][1]).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_pair = (normalized[left_idx][0], normalized[right_idx][0])
    failed = best_ratio >= 0.95
    result = "fail" if failed else "pass"
    reasoning = (
        f"结论：[{result}] 病程记录复制粘贴相似度计算完成。\n"
        f"病历具体情况：最高相似度 {best_ratio:.3f}，对应 {best_pair[0]} 与 {best_pair[1]}。\n"
        "判定依据：两次及以上病程记录内容相似度>=95%才认为存在复制粘贴问题。"
    )
    return _result(
        checkpoint=checkpoint,
        result=result,
        reasoning=reasoning,
        recommendation="" if result == "pass" else "请复核高相似病程记录是否存在复制粘贴。",
        source="deterministic_0519_progress_similarity",
    )


def _first_page_text(state: dict[str, Any] | None) -> str:
    if not isinstance(state, dict):
        return ""
    pages = state.get("parsed_pages")
    if isinstance(pages, list) and pages:
        first = pages[0]
        if isinstance(first, dict):
            return str(first.get("text") or "")
    parsed_text = str(state.get("parsed_text") or "")
    match = re.search(r"<<<PAGE\s+1>>>(.*?)(?:<<<PAGE\s+2>>>|$)", parsed_text, flags=re.S)
    return match.group(1) if match else parsed_text[:4000]


def _extract_cover_datetime(text: str, label: str) -> dict[str, Any] | None:
    return _extract_datetime_after_labels(text, (label, f"{label}时间", f"{label}日期"))


def _extract_stay_days(text: str) -> dict[str, Any] | None:
    for pattern in (
        r"实际住院\s*(?P<value>\d{1,4})\s*天",
        r"住院天数\s*[:：]?\s*(?P<value>\d{1,4})\s*天",
        r"住院天数\s*[:：]?\s*(?P<value>\d{1,4})(?!\d)",
        r"住院\s*(?P<value>\d{1,4})\s*天",
    ):
        match = re.search(pattern, text)
        if match:
            return {"value": int(match.group("value")), "quote": _quote_around(text, match.start(), match.end())}
    return None


def _extract_primary_diagnosis(text: str) -> dict[str, Any] | None:
    match = re.search(r"主要诊断\s*[:：]?\s*(?P<value>[^<\n\r。；;]{2,40})", text)
    if not match:
        return None
    value = re.sub(r"<[^>]+>", "", match.group("value"))
    value = re.sub(r"\s+", " ", value).strip(" ：:，,")
    if not value:
        return None
    return {"value": value, "quote": _quote_around(text, match.start(), match.end())}


def _resolve_cover_sheet_fields(
    checkpoint: dict[str, Any],
    section_files: list[dict[str, Any]],
    role_map: dict[str, list[str]],
    state: dict[str, Any] | None,
) -> dict[str, Any] | None:
    cover_sections = _sections_by_roles(section_files, role_map, {"cover_sheet", "administrative_summary"})
    section_text = "\n".join(str(section.get("text") or "") for _, section in cover_sections)
    page_text = _first_page_text(state)
    sources = [("section_text", section_text), ("page_text", page_text)]
    extracted: dict[str, tuple[Any, str, str]] = {}
    for source_name, text in sources:
        if not text:
            continue
        fields = {
            "admission_time": _extract_cover_datetime(text, "入院"),
            "discharge_time": _extract_cover_datetime(text, "出院"),
            "actual_stay_days": _extract_stay_days(text),
            "primary_diagnosis": _extract_primary_diagnosis(text),
        }
        for key, item in fields.items():
            if item and key not in extracted:
                extracted[key] = (item["value"], item["quote"], source_name)
    missing = [
        label
        for key, label in (
            ("admission_time", "入院时间"),
            ("discharge_time", "出院时间"),
            ("actual_stay_days", "实际住院天数"),
            ("primary_diagnosis", "主要诊断"),
        )
        if key not in extracted
    ]
    if missing:
        return _extraction_gap(
            checkpoint=checkpoint,
            reason="、".join(missing),
            expected_sources=[
                "cover_sheet.section_text",
                "parsed_pages[0].text",
            ],
            actual_sources=[source for source, text in sources if text],
        )
    lines = [
        f"入院时间 {_datetime_to_text(extracted['admission_time'][0])}（{extracted['admission_time'][2]}）",
        f"出院时间 {_datetime_to_text(extracted['discharge_time'][0])}（{extracted['discharge_time'][2]}）",
        f"实际住院 {extracted['actual_stay_days'][0]} 天（{extracted['actual_stay_days'][2]}）",
        f"主要诊断 {extracted['primary_diagnosis'][0]}（{extracted['primary_diagnosis'][2]}）",
    ]
    reasoning = (
        "结论：[pass] 首页关键字段抽取完整。\n"
        f"病历具体情况：{'；'.join(lines)}。\n"
        "抽取说明：本检查点仅使用病案首页 section 或首页页文本；不会用入院记录/出院记录/死亡记录补齐后判定首页通过。\n"
        "判定依据：3.3.1 重点检查入院时间、出院时间、主要诊断、住院天数。"
    )
    return _result(
        checkpoint=checkpoint,
        result="pass",
        reasoning=reasoning,
        source="deterministic_0519_cover_sheet_fields",
        evidence="；".join(str(value[1]) for value in extracted.values()),
    )
