from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any


_PAGE_MARKER = re.compile(r"^<<<PAGE\s+(\d+)>>>$", re.MULTILINE)
_PRESET_DIR = Path(__file__).resolve().parents[1] / "chart_platform" / "presets" / "sections"
_SECTION_SPLITTER_ALGORITHM_VERSION = "section_splitter_v4_0519_title_line_guard"
_GENERIC_PROGRESS_PAGE_TITLE_KEYWORDS = frozenset({"病程记录", "病程录"})
_STRICT_TITLE_LINE_ROLES = frozenset({"diagnostic_report", "invasive_procedure_note"})
_CONTINUABLE_PROGRESS_ROLES = frozenset(
    {
        "daily_progress_note",
        "attending_round_note",
        "initial_progress_note",
        "postoperative_initial_note",
        "resuscitation_note",
        "handoff_note",
        "case_discussion_note",
        "preop_discussion_note",
        "death_discussion_note",
        "death_note",
    }
)
_TITLE_LINE_PUNCTUATION_RE = re.compile(r"[。；;，,、]")
_TITLE_LINE_EDGE_RE = re.compile(r"^[#＃\s:：\-—–·•]+|[\s:：\-—–·•]+$")
_PROGRESS_RECORD_START_RE = re.compile(
    r"^(?:"
    r"\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2}"
    r"|[12]\d{3}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"
    r"|记录时间\s*[:：]"
    r"|日常病程记录"
    r"|首次病程记录"
    r"|术后首次病程记录"
    r"|病程记录\s*[:：]"
    r"|(?:主任|副主任|主治|上级)医师查房"
    r")"
)


def load_section_preset(preset_id: str) -> dict[str, Any]:
    preset_path = _PRESET_DIR / f"{preset_id}.json"
    if not preset_path.exists():
        raise ValueError(f"unknown section preset: {preset_id}")
    with preset_path.open("r", encoding="utf-8") as fp:
        raw = json.load(fp)
    return normalize_section_schema(raw)


def normalize_section_schema(raw_schema: Any) -> dict[str, Any]:
    if not isinstance(raw_schema, dict):
        raise ValueError("section_schema must be an object")

    raw_sections = raw_schema.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections:
        raise ValueError("section_schema.sections must be a non-empty array")

    sections: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_sections):
        if not isinstance(item, dict):
            raise ValueError(f"section_schema.sections[{idx}] must be an object")
        section_type = str(item.get("section_type") or "").strip()
        if not section_type:
            raise ValueError(f"section_schema.sections[{idx}].section_type is required")
        title_patterns = item.get("keywords")
        if not isinstance(title_patterns, list) or not title_patterns:
            title_patterns = item.get("title_patterns")
        if not isinstance(title_patterns, list) or not title_patterns:
            raise ValueError(f"section_schema.sections[{idx}].keywords must be a non-empty array")

        normalized_patterns: list[str] = []
        seen_patterns: set[str] = set()
        for pattern in title_patterns:
            value = str(pattern or "").strip()
            if not value or value in seen_patterns:
                continue
            seen_patterns.add(value)
            normalized_patterns.append(value)
        if not normalized_patterns:
            raise ValueError(f"section_schema.sections[{idx}].keywords must contain at least one non-empty pattern")

        semantic_roles: list[str] = []
        for role in item.get("semantic_roles") or []:
            value = str(role or "").strip()
            if value and value not in semantic_roles:
                semantic_roles.append(value)

        sections.append(
            {
                "section_type": section_type,
                "checklist_category": str(item.get("checklist_category") or "").strip() or None,
                "semantic_roles": semantic_roles,
                "keywords": normalized_patterns,
                "is_required": bool(item.get("is_required")),
                "is_multi_instance": bool(item.get("is_multi_instance")),
            }
        )

    batch_category_keys = raw_schema.get("batch_category_keys")
    if not isinstance(batch_category_keys, dict):
        batch_category_keys = {}

    return {
        "schema_id": str(raw_schema.get("schema_id") or "").strip() or "custom_section_schema",
        "schema_name": str(raw_schema.get("schema_name") or "").strip() or "Custom Section Schema",
        "dedupe_window_chars": max(1, int(raw_schema.get("dedupe_window_chars") or 50)),
        "short_section_merge_threshold_chars": max(
            0,
            int(raw_schema.get("short_section_merge_threshold_chars") or 200),
        ),
        "max_sections_per_batch": max(1, int(raw_schema.get("max_sections_per_batch") or 3)),
        "batch_category_keys": {
            str(key).strip(): str(value).strip()
            for key, value in batch_category_keys.items()
            if str(key).strip() and str(value).strip()
        },
        "sections": sections,
    }


def resolve_section_schema(
    section_schema: dict[str, Any] | None = None,
    *,
    preset_id: str = "inpatient_cn_base_v1",
) -> dict[str, Any]:
    if section_schema:
        return normalize_section_schema(section_schema)
    return load_section_preset(preset_id)


def compose_paged_text(
    *,
    parsed_text: str = "",
    parsed_pages: list[dict[str, Any]] | None = None,
) -> str:
    raw_text = str(parsed_text or "")
    if _PAGE_MARKER.search(raw_text):
        return raw_text
    if not parsed_pages:
        return raw_text

    parts: list[str] = []
    for idx, page in enumerate(parsed_pages, start=1):
        if not isinstance(page, dict):
            continue
        page_no = page.get("page_no")
        if not isinstance(page_no, int) or page_no <= 0:
            page_no = idx
        parts.append(f"<<<PAGE {page_no}>>>")
        page_text = str(page.get("text") or "").strip()
        if page_text:
            parts.append(page_text)
    return "\n".join(parts).strip()


def build_page_map(text: str) -> list[tuple[int, int]]:
    markers = list(_PAGE_MARKER.finditer(text))
    if not markers:
        return [(0, 1)]
    return [(match.start(), int(match.group(1))) for match in markers]


def pos_to_page(pos: int, page_map: list[tuple[int, int]]) -> int:
    page = 1
    for marker_pos, page_no in page_map:
        if marker_pos > pos:
            break
        page = page_no
    return page


def pos_to_pages(start: int, end: int, page_map: list[tuple[int, int]]) -> list[int]:
    pages: set[int] = set()
    start_page = pos_to_page(start, page_map)
    for marker_pos, page_no in page_map:
        if marker_pos >= end:
            break
        if marker_pos >= start or page_no == start_page:
            pages.add(page_no)
    if not pages:
        pages.add(start_page)
    return sorted(pages)


def strip_page_markers(text: str) -> str:
    return _PAGE_MARKER.sub("", text)


def scan_all_section_titles(
    text: str,
    *,
    section_schema: dict[str, Any],
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for section_def in section_schema.get("sections") or []:
        for pattern_text in section_def.get("keywords") or []:
            pattern = re.compile(pattern_text)
            for match in pattern.finditer(text):
                ctx_start = max(0, match.start() - 10)
                ctx_end = min(len(text), match.end() + 40)
                context = text[ctx_start:ctx_end].replace("\n", " ").strip()
                matches.append(
                    {
                        "section_type": section_def["section_type"],
                        "checklist_category": section_def.get("checklist_category"),
                        "semantic_roles": list(section_def.get("semantic_roles") or []),
                        "is_required": bool(section_def.get("is_required")),
                        "is_multi_instance": bool(section_def.get("is_multi_instance")),
                        "matched_keyword": pattern_text,
                        "matched_text": match.group(0),
                        "instance_name": context,
                        "char_pos": match.start(),
                    }
                )

    matches.sort(key=lambda item: item["char_pos"])

    dedupe_window_chars = int(section_schema.get("dedupe_window_chars") or 50)
    deduped: list[dict[str, Any]] = []
    for item in matches:
        if deduped and abs(item["char_pos"] - deduped[-1]["char_pos"]) < dedupe_window_chars:
            continue
        deduped.append(item)
    return _filter_page_continuation_titles(text, deduped)


def _line_bounds_at(text: str, pos: int) -> tuple[int, int]:
    line_start = text.rfind("\n", 0, max(0, pos)) + 1
    line_end = text.find("\n", pos)
    if line_end == -1:
        line_end = len(text)
    return line_start, line_end


def _page_marker_before(text: str, pos: int) -> re.Match[str] | None:
    previous: re.Match[str] | None = None
    for match in _PAGE_MARKER.finditer(text, 0, max(0, pos)):
        previous = match
    return previous


def _is_page_start_title_line(text: str, title: dict[str, Any]) -> bool:
    pos = int(title.get("char_pos") or 0)
    line_start, line_end = _line_bounds_at(text, pos)
    marker = _page_marker_before(text, line_start)
    if marker is None or text[marker.end():line_start].strip():
        return False

    line = text[line_start:line_end].strip()
    line = re.sub(r"^[#＃\s:：\-—–·•]+", "", line)
    line = re.sub(r"[\s:：\-—–·•]+$", "", line)
    return line in _GENERIC_PROGRESS_PAGE_TITLE_KEYWORDS


def _title_semantic_roles(title: dict[str, Any] | None) -> set[str]:
    if not title:
        return set()
    return {
        str(role or "").strip()
        for role in title.get("semantic_roles") or []
        if str(role or "").strip()
    }


def _compact_title_line(value: str) -> str:
    line = _TITLE_LINE_EDGE_RE.sub("", str(value or "").strip())
    return re.sub(r"\s+", "", line)


def _is_strict_title_line_match(text: str, title: dict[str, Any]) -> bool:
    """Reject body mentions for high-risk section keywords.

    Some 0519 section presets intentionally include clinical terms such as
    "胸腔穿刺" so titled operation notes can be found.  Those same terms are
    common inside admission histories.  For the high-risk roles, only short
    heading-like lines are allowed to create a new section.
    """
    roles = _title_semantic_roles(title)
    if not (roles & _STRICT_TITLE_LINE_ROLES):
        return True

    pos = int(title.get("char_pos") or 0)
    line_start, line_end = _line_bounds_at(text, pos)
    line = text[line_start:line_end].strip()
    compact_line = _compact_title_line(line)
    keyword = _compact_title_line(str(title.get("matched_text") or title.get("matched_keyword") or ""))
    if not compact_line or not keyword:
        return False
    if _TITLE_LINE_PUNCTUATION_RE.search(line):
        return False
    if len(compact_line) > 32:
        return False
    if keyword not in compact_line:
        return False
    if compact_line == keyword:
        return True
    if "diagnostic_report" in roles and compact_line.endswith(("报告", "报告单", "结果", "诊断")):
        return True
    if compact_line.endswith("记录") and keyword in compact_line:
        return True
    return compact_line.startswith(keyword)


def _first_nonempty_line_after(text: str, pos: int) -> str:
    _line_start, line_end = _line_bounds_at(text, pos)
    cursor = line_end + 1 if line_end < len(text) else line_end
    for raw_line in text[cursor:].splitlines():
        line = raw_line.strip()
        if not line or _PAGE_MARKER.match(line):
            continue
        return line
    return ""


def _previous_fragment_looks_incomplete(text: str, pos: int) -> bool:
    marker = _page_marker_before(text, pos)
    prefix_end = marker.start() if marker is not None else pos
    tail = strip_page_markers(text[:prefix_end]).rstrip()
    tail = tail[-40:]
    return bool(re.search(r"[-－—–/（(]$", tail))


def _has_continuable_progress_role(title: dict[str, Any] | None) -> bool:
    if not title:
        return False
    roles = {str(role or "").strip() for role in title.get("semantic_roles") or []}
    return bool(roles & _CONTINUABLE_PROGRESS_ROLES)


def _starts_new_progress_record(line: str) -> bool:
    return bool(_PROGRESS_RECORD_START_RE.match(str(line or "").strip()))


def _line_looks_like_fragment_continuation(line: str) -> bool:
    normalized = str(line or "").strip()
    if not normalized or _starts_new_progress_record(normalized):
        return False
    return bool(re.match(r"^(?:[A-Za-z][A-Za-z0-9+\-]*[)）]|[)）,，.;；:：/])", normalized))


def _is_generic_progress_page_continuation(
    text: str,
    title: dict[str, Any],
    previous_title: dict[str, Any] | None,
) -> bool:
    if str(title.get("section_type") or "") != "日常病程记录":
        return False
    if str(title.get("matched_keyword") or "").strip() not in _GENERIC_PROGRESS_PAGE_TITLE_KEYWORDS:
        return False
    if not _has_continuable_progress_role(previous_title):
        return False
    if not _is_page_start_title_line(text, title):
        return False
    pos = int(title.get("char_pos") or 0)
    if _previous_fragment_looks_incomplete(text, pos):
        return True
    return _line_looks_like_fragment_continuation(_first_nonempty_line_after(text, pos))


def _filter_page_continuation_titles(
    text: str,
    titles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    for title in titles:
        if not _is_strict_title_line_match(text, title):
            continue
        previous = filtered[-1] if filtered else None
        if _is_generic_progress_page_continuation(text, title, previous):
            continue
        filtered.append(title)
    return filtered


def split_document_sections(
    text: str,
    titles: list[dict[str, Any]],
    *,
    page_map: list[tuple[int, int]],
    section_schema: dict[str, Any],
) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    for idx, title in enumerate(titles):
        start = int(title["char_pos"])
        end = int(titles[idx + 1]["char_pos"]) if idx + 1 < len(titles) else len(text)
        section_text = _PAGE_MARKER.sub("", text[start:end]).strip()
        pages = pos_to_pages(start, end, page_map)
        sections.append(
            {
                "section_type": title["section_type"],
                "checklist_category": title.get("checklist_category"),
                "semantic_roles": list(title.get("semantic_roles") or []),
                "is_required": bool(title.get("is_required")),
                "is_multi_instance": bool(title.get("is_multi_instance")),
                "instance_name": title["instance_name"],
                "pages": pages,
                "text": section_text,
                "char_count": len(section_text),
                "evidence": f"关键词匹配：'{title['matched_keyword']}' 在第 {pages[0]} 页",
            }
        )

    merged_short_sections: list[dict[str, Any]] = []
    short_threshold = int(section_schema.get("short_section_merge_threshold_chars") or 0)
    for section in sections:
        if short_threshold > 0 and section["char_count"] < short_threshold and merged_short_sections:
            prev = merged_short_sections[-1]
            prev["text"] = prev["text"] + "\n" + section["text"]
            prev["char_count"] = len(prev["text"])
            prev["pages"] = sorted(set(prev["pages"] + section["pages"]))
            continue
        merged_short_sections.append(section)

    type_multi = {
        str(item["section_type"]): bool(item.get("is_multi_instance"))
        for item in section_schema.get("sections") or []
    }
    merged: list[dict[str, Any]] = []
    for section in merged_short_sections:
        section_type = section["section_type"]
        if merged and merged[-1]["section_type"] == section_type and not type_multi.get(section_type, True):
            prev = merged[-1]
            prev["text"] = prev["text"] + "\n" + section["text"]
            prev["char_count"] = len(prev["text"])
            prev["pages"] = sorted(set(prev["pages"] + section["pages"]))
            continue
        merged.append(section)
    return merged


def find_not_identified_sections(
    sections: list[dict[str, Any]],
    *,
    section_schema: dict[str, Any],
) -> list[dict[str, Any]]:
    found_types = {str(item.get("section_type") or "") for item in sections}
    not_found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for section_def in section_schema.get("sections") or []:
        section_type = str(section_def.get("section_type") or "")
        if not section_type or section_type in seen:
            continue
        seen.add(section_type)
        if bool(section_def.get("is_required")) and section_type not in found_types:
            not_found.append(
                {
                    "section_type": section_type,
                    "note": "当前上传文件中未识别到此文书",
                }
            )
    return not_found


def attach_checklists_to_sections(
    sections: list[dict[str, Any]],
    *,
    checklists_by_category: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    attached: list[dict[str, Any]] = []
    registry = checklists_by_category or {}
    for section in sections:
        item = dict(section)
        category = item.get("checklist_category")
        checklist = registry.get(category) if category else None
        if isinstance(checklist, dict):
            copied = copy.deepcopy(checklist)
            copied["section_instance"] = item["instance_name"]
            item["checklist"] = copied
        else:
            item["checklist"] = None
        attached.append(item)
    return attached


def build_section_batches(
    sections: list[dict[str, Any]],
    *,
    section_schema: dict[str, Any],
    checklists_by_category: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for index, section in enumerate(sections):
        category = str(section.get("checklist_category") or "").strip()
        if not category:
            continue
        groups.setdefault(category, []).append(
            {
                "section_index": index,
                "instance_name": section["instance_name"],
                "pages": list(section.get("pages") or []),
                "char_count": int(section.get("char_count") or 0),
                "text": str(section.get("text") or ""),
            }
        )

    checklists = checklists_by_category or {}
    batch_category_keys = section_schema.get("batch_category_keys") or {}
    max_sections_per_batch = int(section_schema.get("max_sections_per_batch") or 3)
    batches: list[dict[str, Any]] = []
    for category, category_sections in groups.items():
        category_key = str(batch_category_keys.get(category) or _slug_category_key(category))
        total_chunks = (len(category_sections) + max_sections_per_batch - 1) // max_sections_per_batch
        checklist = checklists.get(category) if isinstance(checklists.get(category), dict) else None
        for chunk_start in range(0, len(category_sections), max_sections_per_batch):
            chunk = category_sections[chunk_start:chunk_start + max_sections_per_batch]
            chunk_index = chunk_start // max_sections_per_batch + 1
            batch_file = (
                f"batch_{category_key}.json"
                if total_chunks == 1
                else f"batch_{category_key}_{chunk_index}.json"
            )
            batches.append(
                {
                    "batch_file": batch_file,
                    "checklist_category": category,
                    "section_count": len(chunk),
                    "total_chars": sum(item["char_count"] for item in chunk),
                    "checklist_items": len((checklist or {}).get("items", [])),
                    "checklist": copy.deepcopy(checklist) if checklist else None,
                    "sections": copy.deepcopy(chunk),
                }
            )
    return batches


# Recall floor: LLM output must recover at least this fraction of the
# regex baseline title count, otherwise we assume the LLM underreported
# (non-determinism / over-merging) and fall back to regex. 0.6 leaves
# headroom for legitimate dedupe-vs-overcount gaps without masking
# "LLM returned 9 when regex found 50" style recall collapses.
_LLM_CLASSIFIER_RECALL_FLOOR = 0.6


def _scan_titles_with_classifier(
    source_text: str,
    resolved_schema: dict[str, Any],
    classifier: str,
) -> tuple[list[dict[str, Any]], str]:
    """Dispatch to regex or LLM title classifier and return (titles, backend_used).

    ``backend_used`` is the **actually executed** classifier, not the requested
    one. Callers (prewarm trace, run_events) should surface it so operators
    can see which path ran rather than only which path was asked for:

      - ``"regex"`` — regex was the only thing that ran (classifier != "llm")
      - ``"llm"`` — LLM ran and met the recall floor; its titles are used
      - ``"llm_fallback_to_regex"`` — LLM ran but returned too few titles
        (or raised); we fall back to the regex baseline to preserve recall

    The regex baseline is always computed (cost is trivial); when we fall
    back, instance_name quality regresses to OCR-fragment style but the
    recall floor is held.
    """
    import logging

    _logger = logging.getLogger(__name__)
    regex_titles = scan_all_section_titles(source_text, section_schema=resolved_schema)

    if classifier != "llm":
        return regex_titles, "regex"

    recall_floor = max(1, int(len(regex_titles) * _LLM_CLASSIFIER_RECALL_FLOOR))

    try:
        from app.services.document_section_llm_classifier import (
            LLMSectionClassifierError,
            classify_sections_with_llm,
        )

        llm_titles = classify_sections_with_llm(
            source_text, section_schema=resolved_schema
        )
        llm_titles = _filter_page_continuation_titles(source_text, llm_titles)
        if llm_titles and len(llm_titles) >= recall_floor:
            return llm_titles, "llm"
        _logger.warning(
            "classifier_backend=llm returned %d titles vs regex %d (floor %d); "
            "falling back to regex to preserve recall",
            len(llm_titles or []),
            len(regex_titles),
            recall_floor,
        )
    except LLMSectionClassifierError as exc:
        _logger.warning(
            "classifier_backend=llm failed (%s); falling back to regex", exc
        )
    except Exception:
        _logger.exception(
            "classifier_backend=llm raised unexpectedly; falling back to regex"
        )
    return regex_titles, "llm_fallback_to_regex"


def scan_document_sections(
    *,
    parsed_text: str = "",
    parsed_pages: list[dict[str, Any]] | None = None,
    section_schema: dict[str, Any] | None = None,
    preset_id: str = "inpatient_cn_base_v1",
    checklists_by_category: dict[str, Any] | None = None,
    classifier: str = "regex",
) -> dict[str, Any]:
    """Scan, split, batch, and attach-checklist for document sections.

    ``classifier`` selects the title-identification backend:
      - ``"regex"`` (default, existing behaviour): keyword finditer + dedupe
        via ``scan_all_section_titles``.
      - ``"llm"``: single-shot LLM classification via
        ``document_section_llm_classifier.classify_sections_with_llm``.
        Falls back to ``"regex"`` if the LLM call/parse fails or the LLM
        returns zero items (so an opt-in deploy cannot regress existing
        behaviour further than the baseline).
    """
    resolved_schema = resolve_section_schema(section_schema, preset_id=preset_id)
    source_text = compose_paged_text(parsed_text=parsed_text, parsed_pages=parsed_pages)
    page_map = build_page_map(source_text)
    titles, classifier_backend_used = _scan_titles_with_classifier(
        source_text, resolved_schema, classifier
    )
    sections = split_document_sections(
        source_text,
        titles,
        page_map=page_map,
        section_schema=resolved_schema,
    )
    sections = attach_checklists_to_sections(
        sections,
        checklists_by_category=checklists_by_category,
    )
    not_identified = find_not_identified_sections(sections, section_schema=resolved_schema)
    batches = build_section_batches(
        sections,
        section_schema=resolved_schema,
        checklists_by_category=checklists_by_category,
    )
    checklist_sections = sum(1 for item in sections if item.get("checklist") is not None)
    return {
        "schema_id": resolved_schema["schema_id"],
        "schema_name": resolved_schema["schema_name"],
        "source_text": source_text,
        "total_chars": len(source_text),
        "total_pages": len(page_map),
        "page_map": page_map,
        "titles": titles,
        "sections": sections,
        "batches": batches,
        "not_identified_in_file": not_identified,
        "classifier_backend_used": classifier_backend_used,
        "summary": {
            "sections_found": len(sections),
            "has_checklist": checklist_sections,
            "no_checklist": len(sections) - checklist_sections,
            "total_checklist_items": sum(len((item.get("checklist") or {}).get("items", [])) for item in sections),
        },
    }


def compute_section_schema_hash(
    section_schema: dict[str, Any] | None,
    facts_contract: dict[str, Any] | None = None,
) -> str:
    """Compute a deterministic hash covering both section_schema and facts_contract.

    The cache bundle depends on both: section_schema drives the split,
    facts_contract drives checklists and result templates. Two authorings
    sharing a schema but differing in contract must not share a cache row.
    """
    parts: list[str] = []
    parts.append(_SECTION_SPLITTER_ALGORITHM_VERSION)
    for obj in (section_schema, facts_contract):
        if isinstance(obj, dict):
            parts.append(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
        else:
            parts.append("null")
    combined = "\n".join(parts)
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()[:16]


def build_document_scan_bundle(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """Compatibility import for callers that historically used this module."""
    from app.services.document_runtime_service import build_document_scan_bundle as _build

    return _build(*args, **kwargs)


ALLOWED_SECTION_STATUSES = {"pending", "ready", "failed"}


def _normalize_section_status(value: str | None) -> str:
    normalized = str(value or "pending").strip().lower()
    if normalized not in ALLOWED_SECTION_STATUSES:
        return "pending"
    return normalized


def get_cached_document_sections(
    conn: Any,
    *,
    case_id: str,
    case_version: int,
    section_schema_hash: str,
) -> dict[str, Any] | None:
    from app.core.database import fetch_one, loads_json

    row = fetch_one(
        conn,
        "SELECT case_version, section_status, sections_json, scan_summary_json "
        "FROM case_document_sections WHERE case_id = %s AND section_schema_hash = %s",
        (case_id, section_schema_hash),
    )
    if not row:
        return None
    if _normalize_section_status(row.get("section_status")) != "ready":
        return None
    if int(row.get("case_version") or 0) != int(case_version):
        return None
    sections = loads_json(row.get("sections_json"), None)
    scan_summary = loads_json(row.get("scan_summary_json"), None)
    if not isinstance(sections, dict):
        return None
    return {
        "sections": sections,
        "scan_summary": scan_summary,
        "cache_hit": True,
    }


def persist_document_sections_cache(
    conn: Any,
    *,
    case_id: str,
    case_version: int,
    section_schema_hash: str,
    sections_json: str,
    scan_summary_json: str | None = None,
    source_run_id: str | None = None,
    section_status: str = "ready",
    error_text: str | None = None,
) -> None:
    from app.core.database import execute, utc_now_iso

    status = _normalize_section_status(section_status)
    normalized_error = str(error_text or "").strip()[:2000] or None
    now = utc_now_iso()

    execute(
        conn,
        """
        INSERT INTO case_document_sections(
          case_id, section_schema_hash, case_version,
          sections_json, scan_summary_json,
          source_run_id, section_status, error_text,
          created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (case_id, section_schema_hash) DO UPDATE SET
          case_version = EXCLUDED.case_version,
          sections_json = EXCLUDED.sections_json,
          scan_summary_json = EXCLUDED.scan_summary_json,
          source_run_id = EXCLUDED.source_run_id,
          section_status = EXCLUDED.section_status,
          error_text = EXCLUDED.error_text,
          updated_at = EXCLUDED.updated_at
        WHERE case_document_sections.section_status != 'ready'
           OR EXCLUDED.section_status = 'ready'
        """,
        (
            case_id,
            section_schema_hash,
            int(case_version or 1),
            sections_json,
            scan_summary_json,
            source_run_id,
            status,
            normalized_error,
            now,
            now,
        ),
    )


def _slug_category_key(value: str) -> str:
    base = re.sub(r"[^a-z0-9_]+", "_", str(value or "").strip().lower())
    base = re.sub(r"_+", "_", base).strip("_")
    if base:
        return base
    return f"cat_{hashlib.md5(str(value or '').encode('utf-8')).hexdigest()[:8]}"
