from __future__ import annotations

import re
from typing import Optional


_TABLE_CELL_REQUIRED_PROVENANCE_KEYS = {
    "row_idx",
    "sheet_name",
    "col_letter",
    "raw_value",
    "evidence_subtype",
}

MEDICATION_ALIASES: dict[str, list[str]] = {
    "阿司匹林": ["阿司匹林", "拜阿司匹林", "aspirin"],
    "氯吡格雷": ["氯吡格雷", "波立维", "clopidogrel"],
    "替格瑞洛": ["替格瑞洛", "ticagrelor"],
    "替罗非班": ["替罗非班", "tirofiban"],
    "瑞舒伐他汀": ["瑞舒伐他汀", "瑞舒伐他汀钙", "rosuvastatin"],
    "阿托伐他汀": ["阿托伐他汀", "阿托伐他汀钙", "atorvastatin"],
    "依洛尤单抗": ["依洛尤单抗", "evolocumab", "pcsk9"],
    "奥美拉唑": ["奥美拉唑", "omeprazole", "ppi"],
    "泮托拉唑": ["泮托拉唑", "pantoprazole", "ppi"],
    "艾司奥美拉唑": ["艾司奥美拉唑", "esomeprazole", "ppi"],
    "银杏叶提取物": ["银杏叶提取物", "银杏", "ginkgo"],
}


def _normalize_text(value: str) -> str:
    text = " ".join(str(value or "").split())
    text = re.sub(r"<[^>\n]{1,300}>", " ", text)
    text = re.sub(r"</?w:[^>\n]{1,120}>", " ", text, flags=re.IGNORECASE)
    text = text.replace("|", " ")
    text = " ".join(text.split())
    return text


def _doc_title_key(value: str) -> str:
    text = " ".join(str(value or "").split()).lower()
    text = re.sub(r"\[[^\]]{0,40}发布\]", "", text)
    text = re.sub(r"（[^）]{0,40}发布）", "", text)
    text = re.sub(r"\d{4}年\d{1,2}月(?:\d{1,2}日)?", "", text)
    text = re.sub(r"\.(pdf|docx|doc|txt|md)$", "", text)
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", text)
    return text


def _extract_target_medication(finding: dict) -> str:
    target = str(finding.get("target_medication") or "").strip()
    if target:
        return target
    for item in finding.get("trigger_conditions", []) or []:
        text = str(item or "")
        match = re.search(r"(?:病历用药|用药)\s*[=:：]\s*([^\s；;，,]+)", text)
        if match:
            return match.group(1).strip()
        related = re.search(r"(?:关联用药|目标用药)\s*[=:：]\s*([^\n；;]+)", text)
        if related:
            values = [part.strip() for part in re.split(r"[、,，/]", related.group(1)) if part.strip()]
            if values:
                return values[0]
    return ""


def _medication_aliases(medication: str) -> list[str]:
    name = str(medication or "").strip()
    if not name:
        return []
    for canonical, aliases in MEDICATION_ALIASES.items():
        if name == canonical or name in aliases:
            return aliases[:6]
    return [name]


def _is_low_quality_quote(text: str) -> bool:
    if not text:
        return True
    if re.search(r"(?:w:tab|w:spacing|xmlns:)", text, flags=re.IGNORECASE):
        return True
    meaningful = re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", text)
    return len(meaningful) < 12


def _chunk_priority(chunk: dict, medication: str, fallback_rank: int) -> float:
    raw_score = chunk.get("retrieval_score")
    score = float(raw_score) if isinstance(raw_score, (int, float)) else max(0.0, 0.9 - fallback_rank * 0.08)
    text = _normalize_text(chunk.get("text", ""))
    source = str(chunk.get("_evidence_source") or chunk.get("source_scope") or "").lower()

    aliases = _medication_aliases(medication)
    if aliases and any(token.lower() in text.lower() for token in aliases):
        score += 0.45

    if source == "case":
        if any(token in text for token in ["医嘱", "给药", "口服", "静滴", "bid", "qd", "剂量", "诊疗经过"]):
            score += 0.12
    if source == "kb":
        score += min(
            0.28,
            0.05
            * sum(1 for token in ["推荐", "禁忌", "适应证", "剂量", "疗程", "证据", "卒中", "抗血小板", "抗凝"] if token in text),
        )

    if _is_low_quality_quote(text):
        score -= 0.45
    return score


def _chunk_source(item: dict) -> str:
    return str(item.get("_evidence_source") or item.get("source_scope") or "").lower()


def _is_table_cell_candidate(item: dict) -> bool:
    return (
        str(item.get("_evidence_source") or "").strip().lower() == "table_cell"
        or str(item.get("source_kind") or "").strip().lower() == "table_cell"
    )


def _normalise_table_cell_candidate(item: dict, index: int) -> dict | None:
    source_id = str(item.get("source_id") or item.get("cell_source_id") or "").strip()
    if len([part for part in source_id.split(":") if part]) < 3:
        return None
    provenance = item.get("provenance")
    if not isinstance(provenance, dict):
        return None
    normalised_provenance = dict(provenance)
    if not str(normalised_provenance.get("evidence_subtype") or "").strip():
        normalised_provenance["evidence_subtype"] = "primary"
    if any(key not in normalised_provenance for key in _TABLE_CELL_REQUIRED_PROVENANCE_KEYS):
        return None

    raw_value = str(normalised_provenance.get("raw_value") or "")
    quote_text = str(item.get("quote_text") or item.get("text") or raw_value)[:320]
    return {
        "evidence_id": str(item.get("evidence_id") or item.get("id") or f"_tmp_table_cell_{index}"),
        "doc_title": item.get("doc_title") or "table_cell",
        "doc_version": item.get("doc_version") or "uploaded",
        "page_no": None,
        "paragraph_id": None,
        "quote_text": quote_text,
        "retrieval_score": item.get("retrieval_score"),
        "source_scope": "case",
        "_evidence_source": "table_cell",
        "source_kind": "table_cell",
        "source_id": source_id,
        "source_chunk_id": None,
        "provenance": normalised_provenance,
    }


def _resolve_source_reference(chunk: dict) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Return reviewer preview identifiers carried by the selected evidence chunk.

    Step 2b only auto-populates KB evidence. Case file provenance is added later
    once multi-file case chunks carry stable file-level identifiers.
    """
    source = _chunk_source(chunk)
    source_kind = chunk.get("source_kind")
    source_id = chunk.get("source_id")
    source_chunk_id = chunk.get("source_chunk_id")

    if source == "kb":
        source_kind = str(source_kind or "kb")
        source_id = str(source_id or chunk.get("doc_id") or "") or None
        source_chunk_id = str(source_chunk_id or chunk.get("chunk_id") or "") or None
    elif source == "case":
        source_kind = str(source_kind or "case")
        source_id = str(source_id or chunk.get("file_id") or "") or None
        source_chunk_id = None
    elif source == "table_cell":
        source_kind = "table_cell"
        source_id = str(source_id or chunk.get("cell_source_id") or "") or None
        source_chunk_id = None

    return (
        str(source_kind).strip() or None if source_kind is not None else None,
        str(source_id).strip() or None if source_id is not None else None,
        str(source_chunk_id).strip() or None if source_chunk_id is not None else None,
    )


def _select_chunks(
    finding: dict,
    evidence_chunks: list[dict],
    *,
    max_total: int = 4,
    require_case_anchor: bool = False,
) -> list[dict]:
    medication = _extract_target_medication(finding)
    medication_aliases = _medication_aliases(medication)
    ranked = sorted(
        (dict(chunk, _priority=_chunk_priority(chunk, medication, idx)) for idx, chunk in enumerate(evidence_chunks)),
        key=lambda item: float(item.get("_priority", 0.0)),
        reverse=True,
    )

    case_pool = [item for item in ranked if _chunk_source(item) == "case"]
    kb_pool = [item for item in ranked if _chunk_source(item) == "kb"]
    rest_pool = [item for item in ranked if item not in case_pool and item not in kb_pool]

    selected: list[dict] = []
    selected_kb_doc_titles: set[str] = set()

    def _has_structured_asset_ref(item: dict) -> bool:
        ref = item.get("structured_asset_ref")
        return isinstance(ref, dict) and bool(ref)

    def _append_kb_if_new_doc(item: dict) -> bool:
        title = str(item.get("doc_title") or "").strip()
        key = _doc_title_key(title)
        if _has_structured_asset_ref(item):
            if key:
                selected_kb_doc_titles.add(key)
            selected.append(item)
            return True
        if not key:
            selected.append(item)
            return True
        if key in selected_kb_doc_titles:
            return False
        selected_kb_doc_titles.add(key)
        selected.append(item)
        return True

    if case_pool:
        selected.append(case_pool[0])
    if kb_pool:
        preferred_kb = None
        if medication_aliases:
            for item in kb_pool:
                text = _normalize_text(item.get("text", "")).lower()
                if any(alias.lower() in text for alias in medication_aliases):
                    preferred_kb = item
                    break
        _append_kb_if_new_doc(preferred_kb or kb_pool[0])

        # Prefer diverse guideline sources: at least 2 unique KB docs when available.
        for item in kb_pool:
            if len(selected_kb_doc_titles) >= 2:
                break
            _append_kb_if_new_doc(item)

    for pool in [case_pool[1:], kb_pool, rest_pool]:
        for item in pool:
            if len(selected) >= max_total:
                break
            source = _chunk_source(item)
            if source == "kb":
                _append_kb_if_new_doc(item)
            else:
                selected.append(item)
        if len(selected) >= max_total:
            break

    seen: set[tuple[str, str, int | None, str]] = set()
    deduped: list[dict] = []
    for item in selected:
        quote = _normalize_text(item.get("text", ""))[:320]
        key = (
            str(item.get("doc_title") or ""),
            str(item.get("paragraph_id") or ""),
            item.get("page_no"),
            quote,
        )
        if key in seen:
            continue
        if _is_low_quality_quote(quote):
            continue
        seen.add(key)
        deduped.append(dict(item, _quote_text=quote))
    if require_case_anchor and case_pool:
        has_case_after_dedup = any(_chunk_source(item) == "case" for item in deduped)
        if not has_case_after_dedup:
            for item in case_pool:
                quote = _normalize_text(item.get("text", ""))[:320]
                if not quote:
                    continue
                key = (
                    str(item.get("doc_title") or ""),
                    str(item.get("paragraph_id") or ""),
                    item.get("page_no"),
                    quote,
                )
                if key in seen:
                    continue
                deduped.insert(0, dict(item, _quote_text=quote))
                seen.add(key)
                break
    return deduped[:max_total]


def bind_evidence(finding: dict, evidence_chunks: list[dict]) -> list[dict]:
    if not evidence_chunks:
        return []

    table_cell_evidence: list[dict] = []
    non_table_chunks: list[dict] = []
    for chunk in evidence_chunks:
        if _is_table_cell_candidate(chunk):
            normalised = _normalise_table_cell_candidate(chunk, len(table_cell_evidence) + 1)
            if normalised:
                table_cell_evidence.append(normalised)
            continue
        non_table_chunks.append(chunk)

    if not non_table_chunks:
        return table_cell_evidence

    finding_type = str(finding.get("finding_type") or "").lower()
    require_case_anchor = finding_type not in {"insufficient", "insufficient_info"}
    selected = _select_chunks(
        finding,
        non_table_chunks,
        max_total=5,
        require_case_anchor=require_case_anchor,
    )
    bound: list[dict] = table_cell_evidence[:]
    for idx, chunk in enumerate(selected):
        raw_score = chunk.get("_priority")
        score = float(raw_score) if isinstance(raw_score, (int, float)) else max(0.0, 0.9 - idx * 0.08)
        source_kind, source_id, source_chunk_id = _resolve_source_reference(chunk)
        bound.append(
            {
                "evidence_id": f"_tmp_{idx}",
                "doc_title": chunk.get("doc_title") or "uploaded_case",
                "doc_version": chunk.get("doc_version") or "uploaded",
                "page_no": chunk.get("page_no"),
                "paragraph_id": chunk.get("paragraph_id"),
                "quote_text": str(chunk.get("_quote_text") or _normalize_text(chunk.get("text", "")))[:320],
                "retrieval_score": round(score, 4),
                "source_scope": chunk.get("_evidence_source") or chunk.get("source_scope") or "unknown",
                "source_kind": source_kind,
                "source_id": source_id,
                "source_chunk_id": source_chunk_id,
                **({"provenance": chunk.get("provenance")} if isinstance(chunk.get("provenance"), dict) else {}),
                **({"structured_asset_ref": chunk.get("structured_asset_ref")} if isinstance(chunk.get("structured_asset_ref"), dict) else {}),
                **({"quote_hash": chunk.get("structured_asset_ref", {}).get("quote_hash")} if isinstance(chunk.get("structured_asset_ref"), dict) and chunk.get("structured_asset_ref", {}).get("quote_hash") else {}),
            }
        )
    return bound
