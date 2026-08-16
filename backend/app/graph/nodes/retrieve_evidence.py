from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_all
from app.graph.state import GraphState
from app.graph.id_utils import ensure_finding_id
from app.llm.integration import llm_rerank_evidence
from app.retrieval.pg_qdrant_stack import (
    index_case_chunks,
    search_case_hybrid,
)
from app.retrieval.reranker import rerank as cross_encoder_rerank
from app.graph.domain_profile import DomainProfile
from app.services.kb_service import check_kb_readiness, list_bound_doc_ids_for_skills
from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    DocumentRetrievalGatewayError,
    RequestedScope,
    search as search_documents,
)

_SEED_PPI_REFERENCE_DOC_ID = "seed-ppi-prescription-review-reference-kb"
logger = logging.getLogger(__name__)


def _is_chart_qc_v2_retrieve_step(state: GraphState, conn: Any) -> bool:
    if conn is None or not hasattr(conn, "commit"):
        return False
    capability_type = str(state.get("current_capability_type") or "").strip()
    if capability_type != "chart_qc":
        return False
    step_meta = state.get("current_pipeline_step") or {}
    return str(step_meta.get("step") or "").strip() == "retrieve_evidence"


def _close_chart_qc_retrieve_transaction(state: GraphState, conn: Any, *, reason: str) -> None:
    """Close V2 chart-QC metadata transactions before long retrieval work."""
    if not _is_chart_qc_v2_retrieve_step(state, conn):
        return
    try:
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("chart_qc retrieve_evidence failed to close transaction before %s", reason)
        raise RuntimeError(f"chart_qc retrieve_evidence could not close transaction before {reason}: {exc}") from exc


def _fetch_rule_ref_doc_ids_by_ref(
    conn: Any,
    rule_refs: list[str],
    *,
    readable_set: set[str],
) -> dict[str, list[str]]:
    clean_refs = _dedupe_doc_ids(rule_refs)
    if not clean_refs:
        return {}
    rows = fetch_all(
        conn,
        """
        SELECT rule_id, kb_doc_id
          FROM rule_asset_sources
         WHERE rule_id = ANY(%s)
           AND kb_doc_id IS NOT NULL
        """,
        (clean_refs,),
    )
    by_ref: dict[str, list[str]] = {ref: [] for ref in clean_refs}
    seen: dict[str, set[str]] = {ref: set() for ref in clean_refs}
    for row in rows:
        doc_id = str(row.get("kb_doc_id") or "").strip()
        if not doc_id or doc_id not in readable_set:
            continue
        rule_id = str(row.get("rule_id") or "").strip()
        target_refs = [rule_id] if rule_id in by_ref else clean_refs
        for ref in target_refs:
            if doc_id in seen[ref]:
                continue
            seen[ref].add(doc_id)
            by_ref[ref].append(doc_id)
    return by_ref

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

_QUERY_TERM_STOPWORDS = {
    "skill", "skills", "rule", "rules", "md", "markdown", "import", "template",
    "check", "condition", "action", "trigger", "finding", "findings",
    "review", "pipeline", "node", "graph", "json", "yaml", "dsl", "runtime",
    "checkpoint", "dedupe", "fact", "facts", "rule_id", "ruleid",
    "md_import_rule", "gated_rules", "trigger_conditions", "patient_facts",
    "emits_finding", "specific_skill", "global", "version", "label",
    "规则", "模板", "导入", "技能", "节点", "流程", "字段",
}

_QUERY_TERM_NOISE_PATTERNS = [
    re.compile(r"^[a-f0-9]{8}-[a-f0-9-]{27,}$", re.IGNORECASE),  # UUID-like
    re.compile(r"^(?:md_)?rule[_-]?\d+$", re.IGNORECASE),  # md_rule_12 / rule-3
    re.compile(r"^[a-z_]+(?:\.[a-z_]+){1,4}$", re.IGNORECASE),  # dotted field paths
]


def _is_noisy_query_term(value: str) -> bool:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        return True
    lower = text.lower()
    if lower in _QUERY_TERM_STOPWORDS:
        return True
    if any(pattern.search(lower) for pattern in _QUERY_TERM_NOISE_PATTERNS):
        return True

    # Mostly technical tokens without clinical semantics.
    latin_tokens = re.findall(r"[a-z]{2,}", lower)
    if latin_tokens and all(token in _QUERY_TERM_STOPWORDS for token in latin_tokens):
        return True
    return False


def _normalize_query_terms(values: list[str], *, max_items: int = 40, max_term_len: int = 60) -> list[str]:
    seen: set[str] = set()
    terms: list[str] = []
    for raw in values:
        value = " ".join(str(raw or "").split())
        if not value:
            continue
        if len(value) > max_term_len:
            value = value[:max_term_len]
        if _is_noisy_query_term(value):
            continue
        if value in seen:
            continue
        seen.add(value)
        terms.append(value)
        if len(terms) >= max_items:
            break
    return terms


def _extract_short_tokens(values: list[str], *, limit: int = 8) -> list[str]:
    terms: list[str] = []
    for raw in values:
        text = str(raw or "")
        for token in re.findall(r"[A-Za-z]{2,}|[\u4e00-\u9fff]{2,}", text):
            value = token.strip()
            if not value:
                continue
            if _is_noisy_query_term(value):
                continue
            terms.append(value)
            if len(terms) >= limit * 3:
                break
        if len(terms) >= limit * 3:
            break
    deduped = _normalize_query_terms(terms, max_items=limit, max_term_len=24)
    return deduped[:limit]


def _medication_aliases(medication: str) -> list[str]:
    name = str(medication or "").strip()
    if not name:
        return []
    for canonical, aliases in MEDICATION_ALIASES.items():
        if name == canonical or name in aliases:
            return aliases[:6]
    return [name]


def _score_value(item: dict[str, Any]) -> float:
    raw = item.get("retrieval_score")
    if isinstance(raw, (int, float)):
        return float(raw)
    return 0.0


def _normalize_text(value: str) -> str:
    text = " ".join(str(value or "").split())
    text = text.replace("|", " ")
    text = text.replace("<", " ").replace(">", " ")
    return " ".join(text.split())


def _doc_title_key(value: str) -> str:
    text = " ".join(str(value or "").split()).lower()
    text = re.sub(r"\[[^\]]{0,40}发布\]", "", text)
    text = re.sub(r"（[^）]{0,40}发布）", "", text)
    text = re.sub(r"\d{4}年\d{1,2}月(?:\d{1,2}日)?", "", text)
    text = re.sub(r"\.(pdf|docx|doc|txt|md)$", "", text)
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", text)
    return text


def _append_evidence_candidates(finding: dict[str, Any], candidates: list[dict]) -> None:
    existing = finding.get("_evidence_candidates")
    merged = list(existing) if isinstance(existing, list) else []
    merged.extend(candidates)
    finding["_evidence_candidates"] = merged


def _asset_source_ref_candidates(finding: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = finding.get("_evidence_candidates")
    if not isinstance(candidates, list):
        return []
    result: list[dict[str, Any]] = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        ref = item.get("structured_asset_ref")
        source = str(item.get("_evidence_source") or item.get("source_scope") or "").lower()
        if source == "kb" and isinstance(ref, dict) and ref:
            result.append(item)
    return result


def _dedupe_trace_hits(items: list[dict]) -> list[dict]:
    seen: set[tuple[str, str, str]] = set()
    deduped: list[dict] = []
    for item in items:
        key = (
            str(item.get("_evidence_source") or item.get("source_scope") or ""),
            str(item.get("doc_id") or item.get("source_id") or ""),
            str(item.get("chunk_id") or item.get("source_chunk_id") or item.get("paragraph_id") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def _evidence_source_with_asset_candidates(base_source: str, asset_candidates: list[dict]) -> str:
    if not asset_candidates:
        return base_source
    if base_source in {"", "none"}:
        return "asset_source_refs"
    if "kb" in base_source:
        return base_source
    return f"{base_source}+asset_source_refs"


def _filter_hits_for_structured_authority(finding: dict[str, Any], selected_hits: list[dict]) -> list[dict]:
    if not finding.get("requires_structured_kb_evidence"):
        return selected_hits
    return [
        item
        for item in selected_hits
        if str(item.get("_evidence_source") or item.get("source_scope") or "").lower() != "kb"
    ]


def _evidence_source_from_hits(hits: list[dict]) -> str:
    sources = {
        str(item.get("_evidence_source") or item.get("source_scope") or "").lower()
        for item in hits
    }
    if "case" in sources and "kb" in sources:
        return "case+kb"
    if "case" in sources:
        return "case"
    if "kb" in sources:
        return "kb"
    return "none"


def _finding_rule_refs(finding: dict[str, Any]) -> list[str]:
    refs: list[str] = []
    for raw in (finding.get("rule_ref"), finding.get("source_rule_ref")):
        value = str(raw or "").strip()
        if value:
            refs.append(value)
    raw_refs = finding.get("_rule_refs")
    if isinstance(raw_refs, list):
        refs.extend(str(item) for item in raw_refs if str(item or "").strip())
    trigger = finding.get("trigger_conditions") or []
    if isinstance(trigger, dict):
        trigger = [trigger]
    for item in trigger if isinstance(trigger, list) else []:
        if isinstance(item, dict):
            value = str(item.get("rule_ref") or "").strip()
            if value:
                refs.append(value)
    seen: set[str] = set()
    deduped: list[str] = []
    for ref in refs:
        if ref in seen:
            continue
        seen.add(ref)
        deduped.append(ref)
    return deduped


def _runtime_reference_doc_ids(state: GraphState) -> list[str]:
    reference_scope = state.get("reference_scope") or {}
    raw_doc_ids = reference_scope.get("doc_ids") if isinstance(reference_scope, dict) else []
    if not isinstance(raw_doc_ids, list):
        return []
    doc_ids: list[str] = []
    seen: set[str] = set()
    for item in raw_doc_ids:
        value = str(item or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        doc_ids.append(value)
    return doc_ids


def _is_internal_seed_reference_doc_id(doc_id: str) -> bool:
    return str(doc_id or "").strip() == _SEED_PPI_REFERENCE_DOC_ID


def _dedupe_doc_ids(doc_ids: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in doc_ids:
        doc_id = str(item or "").strip()
        if not doc_id or doc_id in seen:
            continue
        seen.add(doc_id)
        result.append(doc_id)
    return result


def _resolve_finding_kb_scope_doc_ids(
    *,
    runtime_reference_doc_ids: list[str],
    selected_bound_doc_ids: list[str],
    fallback_bound_doc_ids: list[str],
    rule_ref_doc_ids: list[str],
) -> tuple[list[str], str]:
    if runtime_reference_doc_ids:
        return _dedupe_doc_ids(runtime_reference_doc_ids), "resolved_reference_scope"

    doc_ids = _dedupe_doc_ids([*selected_bound_doc_ids, *rule_ref_doc_ids])
    if doc_ids:
        non_seed_doc_ids = [doc_id for doc_id in doc_ids if not _is_internal_seed_reference_doc_id(doc_id)]
        if non_seed_doc_ids:
            doc_ids = non_seed_doc_ids
        scopes: list[str] = []
        if any(doc_id in selected_bound_doc_ids for doc_id in doc_ids):
            scopes.append("selected_skills")
        if any(doc_id in rule_ref_doc_ids for doc_id in doc_ids):
            scopes.append("rule_asset_sources")
        return doc_ids, "+".join(scopes) or "selected_skills"

    fallback_doc_ids = _dedupe_doc_ids(fallback_bound_doc_ids)
    if fallback_doc_ids:
        return fallback_doc_ids, "all_bound_fallback"
    return [], "none"


def _is_noisy_text(value: str) -> bool:
    text = str(value or "")
    if not text:
        return True
    if re.search(r"(?:w:tab|w:spacing|xmlns:|</?w:)", text, flags=re.IGNORECASE):
        return True
    lower = text.lower()
    if re.search(r"(doi:|pmid|all rights reserved|copyright|published online|journal|vol\.|issue)", lower):
        return True
    english_names = re.findall(r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}", text)
    if len(english_names) >= 5 and not re.search(r"(recommend|guideline|dose|contraindication)", lower):
        return True
    meaningful = re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", text)
    if len(meaningful) < 14:
        return True
    return False


def _extract_medication_name(finding: dict[str, Any]) -> str:
    target = str(finding.get("target_medication") or "").strip()
    if target:
        return target

    trigger = finding.get("trigger_conditions") or {}
    trigger_values: list[str] = []
    if isinstance(trigger, dict):
        meds = trigger.get("target_medications") or []
        if isinstance(meds, list):
            for med in meds:
                value = str(med or "").strip()
                if value:
                    return value
        target_text = str(trigger.get("target_medication_text") or "").strip()
        if target_text:
            return target_text
        trigger_values = [str(value) for value in trigger.values() if isinstance(value, str) and value.strip()]
    else:
        trigger_values = [str(item or "") for item in trigger or []]

    for text in trigger_values:
        match = re.search(r"(?:病历用药|用药)\s*[=:：]\s*([^\s；;，,]+)", text)
        if match:
            return match.group(1).strip()
        related = re.search(r"(?:关联用药|目标用药)\s*[=:：]\s*([^\n；;]+)", text)
        if related:
            values = [part.strip() for part in re.split(r"[、,，/]", related.group(1)) if part.strip()]
            if values:
                return values[0]
    return ""


def _quality_bonus(item: dict[str, Any], medication: str) -> float:
    text = _normalize_text(str(item.get("text") or ""))
    source = str(item.get("_evidence_source") or item.get("source_scope") or "").lower()
    bonus = 0.0

    aliases = _medication_aliases(medication)
    if aliases and any(token.lower() in text.lower() for token in aliases):
        bonus += 0.45

    if source == "case":
        if any(token in text for token in ["医嘱", "给药", "口服", "静滴", "bid", "qd", "剂量", "诊疗经过"]):
            bonus += 0.12
    if source == "kb":
        hits = sum(
            1
            for token in ["推荐", "禁忌", "适应证", "剂量", "疗程", "证据", "级", "类", "卒中", "抗血小板", "抗凝"]
            if token in text
        )
        bonus += min(0.32, hits * 0.05)

    if _is_noisy_text(text):
        bonus -= 0.65
    return bonus


def _reweight_hits(hits: list[dict], medication: str) -> list[dict]:
    weighted: list[dict] = []
    for item in hits:
        enriched = dict(item)
        base = float(enriched.get("_adjusted_score", _score_value(enriched)))
        enriched["_adjusted_score"] = base + _quality_bonus(enriched, medication)
        weighted.append(enriched)
    weighted.sort(key=lambda row: float(row.get("_adjusted_score", 0.0)), reverse=True)
    return weighted


def _filter_noisy_kb_hits(hits: list[dict]) -> tuple[list[dict], int]:
    """Drop obvious KB noise; keep one fallback KB item if all KB hits are noisy."""
    clean: list[dict] = []
    noisy_kb: list[dict] = []
    for item in hits:
        source = str(item.get("_evidence_source") or item.get("source_scope") or "").lower()
        if source == "kb" and _is_noisy_text(str(item.get("text") or "")):
            noisy_kb.append(item)
            continue
        clean.append(item)

    has_kb_clean = any(
        str(item.get("_evidence_source") or item.get("source_scope") or "").lower() == "kb"
        for item in clean
    )
    if has_kb_clean:
        return clean, len(noisy_kb)

    # Keep one noisy KB fallback to avoid turning KB source into hard-zero.
    if noisy_kb:
        return clean + noisy_kb[:1], max(0, len(noisy_kb) - 1)
    return clean, 0


def _apply_domain_filter(hits: list[dict], dp: DomainProfile | None) -> tuple[list[dict], int]:
    """Penalise cross-domain KB hits based on DomainProfile forbidden_topics.

    Returns (filtered_hits, cross_domain_count).
    """
    if not dp or dp.is_weak_filter() or not dp.forbidden_topics:
        return hits, 0

    cross_domain_count = 0
    result: list[dict] = []
    for item in hits:
        source = str(item.get("_evidence_source") or item.get("source_scope") or "").lower()
        if source != "kb":
            result.append(item)
            continue

        text = str(item.get("text") or "")
        domain_check = dp.is_in_domain(text)
        enriched = dict(item)
        if domain_check is False:
            enriched["_adjusted_score"] = float(enriched.get("_adjusted_score", 0.0)) - 2.0
            enriched["_cross_domain"] = True
            cross_domain_count += 1
        result.append(enriched)

    result.sort(key=lambda row: float(row.get("_adjusted_score", 0.0)), reverse=True)
    return result, cross_domain_count


def _merge_case_and_kb_hits(case_hits: list[dict], kb_hits: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}

    def _insert(items: list[dict], source: str) -> None:
        bonus = 0.12 if source == "case" else 0.08
        for item in items:
            chunk_id = item.get("chunk_id")
            if not chunk_id:
                continue

            candidate = dict(item)
            candidate["_evidence_source"] = source
            candidate["_adjusted_score"] = _score_value(candidate) + bonus

            existing = merged.get(chunk_id)
            if not existing or float(candidate["_adjusted_score"]) > float(existing.get("_adjusted_score", -1)):
                merged[chunk_id] = candidate

    _insert(case_hits, "case")
    _insert(kb_hits, "kb")

    ranked = sorted(merged.values(), key=lambda row: float(row.get("_adjusted_score", 0.0)), reverse=True)
    return ranked


def _ensure_source_coverage(
    selected_hits: list[dict],
    all_hits: list[dict],
    *,
    medication: str,
    query_terms: list[str],
    min_case_hits: int = 1,
    min_kb_hits: int = 1,
) -> list[dict]:
    if not all_hits:
        return []

    selected_by_id: dict[str, dict] = {}
    for item in selected_hits:
        chunk_id = item.get("chunk_id")
        if chunk_id:
            selected_by_id[chunk_id] = item

    def _fill_source(source: str, minimum: int) -> None:
        selected_count = sum(1 for item in selected_by_id.values() if item.get("_evidence_source") == source)
        if selected_count >= minimum:
            return
        source_items = [item for item in all_hits if item.get("_evidence_source") == source]
        source_items.sort(
            key=lambda item: (
                _source_specificity_score(item, source=source, medication=medication, query_terms=query_terms),
                float(item.get("_adjusted_score", 0.0)),
            ),
            reverse=True,
        )
        for item in source_items:
            if item.get("_evidence_source") != source:
                continue
            chunk_id = item.get("chunk_id")
            if not chunk_id or chunk_id in selected_by_id:
                continue
            selected_by_id[chunk_id] = item
            selected_count += 1
            if selected_count >= minimum:
                break

    _fill_source("case", min_case_hits)
    _fill_source("kb", min_kb_hits)

    ordered = sorted(selected_by_id.values(), key=lambda row: float(row.get("_adjusted_score", 0.0)), reverse=True)
    return ordered[:8]


def _source_specificity_score(
    item: dict[str, Any],
    *,
    source: str,
    medication: str,
    query_terms: list[str],
) -> float:
    raw_text = _normalize_text(str(item.get("text") or ""))
    text = raw_text.lower()
    score = 0.0
    aliases = [token.lower() for token in _medication_aliases(medication)]
    if source == "kb":
        if _is_noisy_text(raw_text):
            score -= 1.4
        if aliases and any(token in text for token in aliases):
            score += 3.0
        for term in query_terms[:10]:
            token = str(term or "").strip().lower()
            if len(token) < 2:
                continue
            if token in text:
                score += 0.24
        if any(keyword in text for keyword in ["推荐", "禁忌", "适应证", "剂量", "疗程", "证据"]):
            score += 0.35
    elif source == "case":
        if aliases and any(token in text for token in aliases):
            score += 1.6
        if any(keyword in text for keyword in ["医嘱", "给药", "剂量", "病程", "诊疗经过"]):
            score += 0.2
    return score


def _case_doc_title(state: GraphState) -> str:
    files = state.get("files", []) or []
    if files:
        first = files[0]
        name = str(first.get("original_name") or "").strip()
        if name:
            return name
    return "uploaded_case"


def _build_mock_case_hits(case_chunks: list[dict[str, Any]], *, doc_title: str) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for index, chunk in enumerate(case_chunks):
        text = _normalize_text(str(chunk.get("text") or chunk.get("content") or ""))
        if not text:
            continue
        hits.append(
            {
                "chunk_id": str(chunk.get("chunk_id") or f"mock-case-{index + 1}"),
                "file_id": chunk.get("file_id"),
                "file_order": chunk.get("file_order"),
                "page_no": _safe_int(chunk.get("page_no"), index + 1),
                "paragraph_id": str(
                    chunk.get("paragraph_id")
                    or chunk.get("chunk_id")
                    or f"mock-paragraph-{index + 1}"
                ),
                "text": text[:1600],
                "doc_title": str(chunk.get("doc_title") or chunk.get("file_name") or doc_title),
                "source_scope": "case",
                "_evidence_source": "case",
                "retrieval_score": max(0.1, 0.92 - index * 0.04),
            }
        )
        if len(hits) >= 32:
            break
    return hits


def _select_mock_case_hits(
    finding: dict[str, Any],
    case_hits: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str], str]:
    trigger_conds = finding.get("trigger_conditions") or []
    if isinstance(trigger_conds, dict):
        trigger_conds = [str(value) for value in trigger_conds.values() if value]
    elif isinstance(trigger_conds, list) and trigger_conds and isinstance(trigger_conds[0], dict):
        trigger_conds = [str(item.get("check") or item.get("checkpoint_id") or "") for item in trigger_conds if isinstance(item, dict)]
    else:
        trigger_conds = [str(item) for item in trigger_conds]

    query_terms: list[str] = []
    query_terms.extend(
        _normalize_query_terms(
            [str(item) for item in (finding.get("evidence_queries") or [])],
            max_items=10,
            max_term_len=80,
        )
    )
    query_terms.extend(_extract_short_tokens(trigger_conds, limit=8))
    query_terms.extend(
        _extract_short_tokens([str(item) for item in (finding.get("focus_terms") or [])], limit=6)
    )

    medication = _extract_medication_name(finding)
    if medication:
        query_terms.extend(_medication_aliases(medication))

    query_terms = _normalize_query_terms(query_terms, max_items=16, max_term_len=48)
    query = " ".join(query_terms).strip() or "病例 证据"
    lowered_terms = [term.lower() for term in query_terms if term]

    scored_hits: list[dict[str, Any]] = []
    for item in case_hits:
        text = _normalize_text(str(item.get("text") or "")).lower()
        score = float(item.get("retrieval_score") or 0.0)
        match_count = sum(1 for term in lowered_terms[:12] if term in text)
        if match_count:
            score += min(1.2, match_count * 0.2)
        if any(keyword in text for keyword in ["医嘱", "病程", "现病史", "既往史", "过敏", "出血"]):
            score += 0.08
        enriched = dict(item)
        enriched["_adjusted_score"] = score
        scored_hits.append(enriched)

    scored_hits.sort(key=lambda row: float(row.get("_adjusted_score") or 0.0), reverse=True)
    if scored_hits and float(scored_hits[0].get("_adjusted_score") or 0.0) > 0.0:
        return scored_hits[:6], query_terms, query
    return case_hits[:4], query_terms, query


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _resolve_rerank_params(settings: Any, runtime_options: dict[str, Any]) -> tuple[str, int, bool]:
    strategy = str(
        runtime_options.get("rerank_strategy")
        or getattr(settings, "evidence_rerank_strategy", "llm")
        or "llm"
    ).strip().lower()
    if strategy not in {"llm", "bge", "hybrid"}:
        strategy = "llm"

    top_k = _safe_int(
        runtime_options.get("rerank_top_k"),
        _safe_int(getattr(settings, "evidence_rerank_top_k", 8), 8),
    )
    top_k = max(1, min(top_k, 12))

    fallback_raw = runtime_options.get("rerank_llm_fallback_enabled")
    if fallback_raw is None:
        llm_fallback_enabled = bool(getattr(settings, "evidence_rerank_llm_fallback_enabled", True))
    else:
        llm_fallback_enabled = bool(fallback_raw)

    return strategy, top_k, llm_fallback_enabled


def _select_hits_with_rerank(
    *,
    settings: Any,
    runtime_options: dict[str, Any],
    query: str,
    hits: list[dict[str, Any]],
    rerank_input: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    strategy, top_k, llm_fallback_enabled = _resolve_rerank_params(settings, runtime_options)
    meta: dict[str, Any] = {
        "strategy": strategy,
        "backend": "none",
        "rationale": "",
        "llm_fallback_used": False,
        "error": "",
    }

    if not hits:
        meta["backend"] = "heuristic"
        meta["rationale"] = "no candidates"
        return [], meta

    # Prefer dedicated reranker first when strategy includes bge.
    if strategy in {"bge", "hybrid"}:
        bge_ranked = cross_encoder_rerank(
            query=query,
            documents=hits,
            top_k=top_k,
            text_key="text",
            score_key="_rerank_score",
        )
        has_bge_scores = any(isinstance(item.get("_rerank_score"), (int, float)) for item in bge_ranked)

        if bge_ranked and (strategy == "bge" or has_bge_scores or not llm_fallback_enabled):
            meta["backend"] = "bge" if has_bge_scores else "bge_passthrough"
            meta["rationale"] = "dedicated reranker selected candidates"
            return bge_ranked[:top_k], meta

    # Use LLM reranker as fallback (or primary if strategy=llm).
    allow_llm = strategy == "llm" or llm_fallback_enabled
    if allow_llm:
        try:
            rerank_output, _ = llm_rerank_evidence(rerank_input)
            selected_ids = set(rerank_output.get("selected_chunk_ids", []))
            selected_hits = [item for item in hits if item.get("chunk_id") in selected_ids]
            if selected_hits:
                meta["backend"] = "llm" if strategy == "llm" else "llm_fallback"
                meta["rationale"] = str(rerank_output.get("rationale") or "llm selected candidates")
                meta["llm_fallback_used"] = strategy != "llm"
                return selected_hits[:top_k], meta
        except Exception as exc:  # noqa: BLE001
            meta["error"] = f"{type(exc).__name__}: {str(exc)[:180]}"

    # Final fallback: keep high-score candidates from retrieval stage.
    meta["backend"] = "heuristic"
    if meta["error"]:
        meta["rationale"] = f"llm rerank failed: {meta['error']}"
    else:
        meta["rationale"] = "fallback to retrieval score order"
    return hits[:top_k], meta


def retrieve_evidence(state: GraphState, conn) -> GraphState:
    settings = get_settings()
    case_chunks = state.get("chunks", [])
    skill_ids = state.get("skill_ids_used", [])
    trace: list[dict] = []
    retrieval_path = "document_retrieval_gateway"
    runtime_options = state.get("runtime_options") or {}
    skill_run_context = runtime_options.get("skill_run_context") or {}
    use_skill_run_mock_fast_path = bool(getattr(settings, "llm_mock_mode", False)) and (
        str(skill_run_context.get("source") or "").strip() in {"skill_runs", "sandbox"}
    )

    # === Run-level KB readiness pre-flight (P0-1) ===
    kb_check = check_kb_readiness(conn, skill_ids)
    if not kb_check["ready"]:
        state.setdefault("warnings", []).append({
            "node": "retrieve_evidence",
            "message": f"KB not ready: {kb_check['detail']}",
            "severity": "high",
            "kb_diagnostic": kb_check,
        })
        runtime_opts = state.get("runtime_options") or {}
        if runtime_opts.get("strict_mode", True) and not runtime_opts.get("allow_case_only", False):
            state.setdefault("flags", {})["blocked"] = True
            state.setdefault("errors", []).append({
                "node": "retrieve_evidence",
                "message": f"KB pre-flight failed ({kb_check['reason']}): {kb_check['detail']}",
            })
            state["retrieval_trace"] = []
            return state
    # === End pre-flight ===

    user_id = str(state.get("user_id") or runtime_options.get("_user_id") or "").strip()
    persisted_run_id = str(state.get("run_id") or "").strip()
    if not user_id or not persisted_run_id:
        state.setdefault("errors", []).append({
            "node": "retrieve_evidence",
            "message": "persisted_review_identity_required",
        })
        state.setdefault("flags", {})["blocked"] = True
        state["retrieval_trace"] = []
        return state
    authorization_context = AuthorizationContext(
        kind="review_run",
        actor_user_id=user_id,
        persisted_run_id=persisted_run_id,
    )

    runtime_reference_doc_ids = _runtime_reference_doc_ids(state)

    # Cache bound doc IDs once per run; intersect with readable set.
    _raw_bound = list_bound_doc_ids_for_skills(
        conn, skill_ids, include_all_bound=False, require_searchable=True,
    )
    selected_bound_doc_ids = _dedupe_doc_ids(_raw_bound)
    fallback_bound_doc_ids: list[str] = []
    if not selected_bound_doc_ids:
        _raw_fallback = list_bound_doc_ids_for_skills(
            conn, skill_ids, include_all_bound=True, require_searchable=True,
        )
        fallback_bound_doc_ids = _dedupe_doc_ids(_raw_fallback)

    findings = state.get("findings", []) or []
    rule_refs_by_index: dict[int, list[str]] = {
        idx: _finding_rule_refs(finding)
        for idx, finding in enumerate(findings)
        if isinstance(finding, dict)
    }
    all_rule_refs = _dedupe_doc_ids(
        [ref for refs in rule_refs_by_index.values() for ref in refs]
    )
    rule_ref_doc_ids_by_ref = _fetch_rule_ref_doc_ids_by_ref(
        conn,
        all_rule_refs,
        readable_set=set(
            _dedupe_doc_ids(
                [
                    *runtime_reference_doc_ids,
                    *selected_bound_doc_ids,
                    *fallback_bound_doc_ids,
                ]
            )
        ),
    )

    _close_chart_qc_retrieve_transaction(state, conn, reason="metadata prefetch")

    if not use_skill_run_mock_fast_path:
        index_case_chunks(
            case_id=str(state.get("case_id") or ""),
            case_version=state.get("case_version"),
            run_id=str(state.get("run_id") or ""),
            chunks=case_chunks,
            doc_title=_case_doc_title(state),
        )
    mock_case_hits = _build_mock_case_hits(case_chunks, doc_title=_case_doc_title(state)) if use_skill_run_mock_fast_path else []

    def _rule_ref_doc_ids(rule_refs: list[str]) -> list[str]:
        if not rule_refs:
            return []
        doc_ids: list[str] = []
        seen: set[str] = set()
        for ref in rule_refs:
            for doc_id in rule_ref_doc_ids_by_ref.get(ref, []):
                if doc_id in seen:
                    continue
                seen.add(doc_id)
                doc_ids.append(doc_id)
        return doc_ids

    # ── rule_ref → citation registry shortcut ──
    # Build a flat citation registry from all review types for rule_ref direct matching
    _flat_citation_registry: dict[str, list[dict[str, Any]]] = {}
    _citation_bundle = state.get("rule_citation_registry_bundle") or {}
    if isinstance(_citation_bundle, dict):
        for _rt_citations in _citation_bundle.values():
            if isinstance(_rt_citations, dict):
                for _ref_key, _entries in _rt_citations.items():
                    if isinstance(_entries, list) and _entries:
                        _flat_citation_registry.setdefault(str(_ref_key), []).extend(_entries)

    def _try_rule_ref_citation(finding: dict[str, Any]) -> list[dict] | None:
        """If finding carries rule_ref(s) and registry has matching entries, return them as evidence hits."""
        from app.services.document_rule_citation_service import normalize_rule_ref
        rule_refs = _finding_rule_refs(finding)

        if not rule_refs or not _flat_citation_registry:
            return None

        citation_hits: list[dict] = []
        for ref in rule_refs:
            normalized = normalize_rule_ref(ref)
            if not normalized:
                continue
            entries = _flat_citation_registry.get(normalized, [])
            for entry in entries[:3]:  # max 3 entries per rule_ref
                if not isinstance(entry, dict):
                    continue
                doc_id = str(entry.get("doc_id") or entry.get("kb_doc_id") or "").strip()
                chunk_id = str(entry.get("source_chunk_id") or entry.get("chunk_id") or "").strip()
                citation_hits.append({
                    "chunk_id": chunk_id or f"rule_citation:{normalized}",
                    "doc_title": str(entry.get("doc_title") or ""),
                    "text": str(entry.get("quote_text") or ""),
                    "retrieval_score": 1.0,
                    "_evidence_source": "kb",
                    "source_scope": "kb",
                    "source_kind": "kb",
                    "source_id": doc_id or None,
                    "doc_id": doc_id or None,
                    "source_chunk_id": chunk_id or None,
                    "source_type": str(entry.get("source_type") or "rule_asset"),
                    "heading": str(entry.get("heading") or ""),
                    "line_no": int(entry.get("line_no") or 0),
                    "_rule_ref": normalized,
                })
        return citation_hits if citation_hits else None

    def _retrieve_for_finding(
        finding: dict[str, Any],
        index: int,
    ) -> tuple[dict[str, Any], list[dict], dict]:
        """Retrieve evidence for a single finding. Returns (finding, selected_hits, trace_entry)."""
        finding_id = ensure_finding_id(finding, index=index + 1)

        if finding.get("finding_type") in ("insufficient_info", "insufficient"):
            finding.setdefault("_evidence_candidates", [])
            return finding, [], {
                "finding_id": finding_id,
                "query": "",
                "evidence_source": "skipped",
                "candidate_chunk_ids": [],
                "rerank_rationale": "insufficient finding does not bind evidence",
            }

        # ── Priority: rule_ref direct citation match ──
        citation_hits = _try_rule_ref_citation(finding)
        if citation_hits:
            _append_evidence_candidates(finding, citation_hits)
            return finding, citation_hits, {
                "finding_id": finding_id,
                "query": finding.get("rule_ref") or finding.get("source_rule_ref") or "",
                "evidence_source": "rule_citation_registry",
                "candidate_chunk_ids": [h.get("chunk_id") for h in citation_hits],
                "rerank_rationale": f"rule_ref direct match: {len(citation_hits)} citation(s) from registry",
                "retrieval_path": "rule_ref_direct",
            }

        if use_skill_run_mock_fast_path:
            asset_candidates = _asset_source_ref_candidates(finding)
            selected_hits, query_terms, query = _select_mock_case_hits(finding, mock_case_hits)
            _append_evidence_candidates(finding, selected_hits)
            trace_hits = _dedupe_trace_hits(selected_hits + asset_candidates)
            evidence_source = _evidence_source_with_asset_candidates(
                "case" if selected_hits else "none",
                asset_candidates,
            )
            return finding, selected_hits, {
                "finding_id": finding_id,
                "query": query,
                "evidence_source": evidence_source,
                "retrieval_path": "mock_case_fast_path",
                "kb_scope": "skipped_in_mock",
                "skill_kb_binding_count": 0,
                "skill_kb_hit_count": 0,
                "vector_backend": getattr(settings, "vector_backend", "mock"),
                "kb_noisy_filtered_count": 0,
                "candidate_chunk_ids": [item.get("chunk_id") or item.get("source_chunk_id") for item in trace_hits],
                "case_candidate_count": len(selected_hits),
                "kb_candidate_count": len(asset_candidates),
                "kb_selected_doc_count": len({str(item.get("doc_id") or item.get("source_id") or "") for item in asset_candidates if str(item.get("doc_id") or item.get("source_id") or "")}),
                "kb_available_doc_count": len({str(item.get("doc_id") or item.get("source_id") or "") for item in asset_candidates if str(item.get("doc_id") or item.get("source_id") or "")}),
                "kb_medication_specific_count": 0,
                "asset_source_ref_candidate_count": len(asset_candidates),
                "asset_source_refs_injected": bool(asset_candidates),
                "rerank_rationale": (
                    f"skill_runs mock path selected {len(selected_hits)} case chunks from local parsed text"
                ),
                "rerank_backend": "mock_case_fast_path",
                "rerank_strategy": "mock_case_fast_path",
                "rerank_llm_fallback_used": False,
                "rerank_error": "",
                "cross_domain_count": 0,
                "domain_profile_confidence": None,
                "case_fallback_used": False,
                "case_fallback_query": "",
                "linearrag_used": False,
                "linearrag_fallback_reason": "mock_case_fast_path",
                "query_terms": query_terms,
            }

        query_terms: list[str] = []
        target_medication = _extract_medication_name(finding)
        trigger_conds = finding.get("trigger_conditions") or []
        if isinstance(trigger_conds, dict):
            trigger_conds = [str(v) for v in trigger_conds.values() if v]
        elif isinstance(trigger_conds, list) and trigger_conds and isinstance(trigger_conds[0], dict):
            trigger_conds = [str(item.get("check") or item.get("checkpoint_id") or "") for item in trigger_conds if isinstance(item, dict)]
        trigger_terms = _extract_short_tokens([str(item) for item in trigger_conds], limit=10)
        focus_terms = _extract_short_tokens([str(item) for item in (finding.get("focus_terms") or [])], limit=10)

        # Phase 3: Use LLM-generated evidence queries from skill reasoning
        evidence_queries = _normalize_query_terms(
            [str(item) for item in (finding.get("evidence_queries") or [])],
            max_items=10,
            max_term_len=80,
        )
        # Extract case-relevant terms from reasoning_path "病历具体情况：" section
        _reasoning_text = str(finding.get("reasoning_path") or "")
        _case_section = ""
        if "病历具体情况：" in _reasoning_text:
            _case_section = _reasoning_text.split("病历具体情况：", 1)[1].split("\n")[0].strip()
        _case_terms = _extract_short_tokens([_case_section], limit=8) if _case_section else []

        if evidence_queries:
            query_terms.extend(evidence_queries)
        else:
            # Fallback: use trigger/focus terms + review-type-specific terms
            query_terms.extend(trigger_terms)
            query_terms.extend(focus_terms)

        # Supplement with case-section terms for better case evidence matching
        if _case_terms:
            query_terms.extend(_case_terms)

        if target_medication:
            query_terms.extend(_medication_aliases(target_medication))

        # Review-type-specific fallback terms — prefer domain profile required_topics
        review_type = finding.get("review_type", "")
        dp_bundle = state.get("domain_profile_bundle") or {}
        dp_dict = dp_bundle.get(review_type)
        dp = DomainProfile.from_dict(dp_dict) if dp_dict else None
        dp_required = (dp_dict or {}).get("required_topics", []) if dp_dict else []
        _REVIEW_TYPE_TERMS = {
            "stroke_medication_review": ["脑卒中", "缺血性卒中", "脑血管", "抗血小板", "抗凝"],
            "pneumonia_medication_review": ["肺炎", "社区获得性肺炎", "抗感染", "抗菌药"],
            "ppi_medication_review": ["质子泵抑制剂", "PPI", "抑酸", "胃食管反流"],
            "antibiotic_medication_review": ["抗菌药", "抗生素", "抗感染", "耐药"],
        }
        if not evidence_queries:
            if dp_required:
                query_terms.extend(dp_required)
            else:
                query_terms.extend(_REVIEW_TYPE_TERMS.get(review_type, ["指南", "推荐", "适应证", "禁忌证", "剂量", "疗程"]))
        query_terms = _normalize_query_terms(query_terms, max_items=36, max_term_len=60)
        query = " ".join(query_terms).strip()
        if len(query) > 500:
            query = query[:500]
        if not query:
            query = "病历 用药 诊断 检验 病程"

        f_case_hits = search_case_hybrid(
            case_id=str(state.get("case_id") or ""),
            case_version=state.get("case_version"),
            run_id=str(state.get("run_id") or ""),
            query=query,
            top_k=40,
        )
        case_fallback_used = False
        case_fallback_query = ""
        if not f_case_hits:
            fallback_terms: list[str] = []
            if target_medication:
                fallback_terms.extend(_medication_aliases(target_medication))
            fallback_terms.extend(trigger_terms[:4])
            fallback_terms.extend(focus_terms[:3])
            fallback_terms.append("病历用药")
            fallback_terms.append("病程记录")
            case_fallback_query = " ".join(
                _normalize_query_terms(fallback_terms, max_items=10, max_term_len=40)
            ).strip()
            if case_fallback_query and case_fallback_query != query:
                fallback_hits = search_case_hybrid(
                    case_id=str(state.get("case_id") or ""),
                    case_version=state.get("case_version"),
                    run_id=str(state.get("run_id") or ""),
                    query=case_fallback_query,
                    top_k=24,
                )
                if fallback_hits:
                    f_case_hits = fallback_hits
                    case_fallback_used = True
        rule_ref_doc_ids = _rule_ref_doc_ids(rule_refs_by_index.get(index, []))
        f_kb_doc_ids, f_kb_scope = _resolve_finding_kb_scope_doc_ids(
            runtime_reference_doc_ids=runtime_reference_doc_ids,
            selected_bound_doc_ids=selected_bound_doc_ids,
            fallback_bound_doc_ids=fallback_bound_doc_ids,
            rule_ref_doc_ids=rule_ref_doc_ids,
        )
        f_kb_binding_count = len(f_kb_doc_ids)
        _linearrag_used = False
        _linearrag_fallback_reason = None
        _linearrag_general_shadow = None
        gateway_trace: dict[str, Any] = {}
        gateway_receipt: dict[str, Any] = {}
        gateway_parent_contexts: list[dict[str, Any]] = []
        if f_kb_doc_ids:
            bundle = search_documents(
                conn,
                query=query,
                authorization_context=authorization_context,
                requested_scope=RequestedScope(
                    requested_doc_ids=tuple(f_kb_doc_ids),
                ),
                candidate_budget=36,
                context_token_budget=800,
            )
            f_kb_hits = list(bundle.candidates)
            gateway_trace = dict(bundle.trace)
            gateway_receipt = dict(bundle.receipt)
            gateway_parent_contexts = [dict(item) for item in bundle.parent_contexts]
            provider = gateway_trace.get("provider") or {}
            provider_name = str(provider.get("provider") or "")
            _linearrag_used = "linearrag" in provider_name
            _linearrag_fallback_reason = provider.get("fallback_reason")
            _linearrag_general_shadow = provider.get("linearrag_general_shadow")
        else:
            f_kb_hits = []
        ranked_hits = _reweight_hits(_merge_case_and_kb_hits(f_case_hits, f_kb_hits), target_medication)[:28]
        hits, kb_noisy_filtered_count = _filter_noisy_kb_hits(ranked_hits)
        hits, cross_domain_count = _apply_domain_filter(hits, dp)
        hits = hits[:24]

        if f_case_hits and f_kb_hits:
            evidence_source = "case+kb"
        elif f_case_hits:
            evidence_source = "case"
        elif f_kb_hits:
            evidence_source = "kb"
        else:
            evidence_source = "none"

        rerank_input = {
            "finding_id": finding.get("finding_id"),
            "finding_type": finding.get("finding_type"),
            "evidence_source": evidence_source,
            "query": query,
            "candidates": [
                {
                    "chunk_id": item.get("chunk_id"),
                    "page_no": item.get("page_no"),
                    "paragraph_id": item.get("paragraph_id"),
                    "text": item.get("text", "")[:220],
                    "doc_title": item.get("doc_title"),
                    "source": item.get("_evidence_source") or item.get("source_scope") or "unknown",
                }
                for item in hits
            ],
            "parent_contexts": [
                {
                    "semantic_parent_id": item.get("semantic_parent_id"),
                    "context_text": str(item.get("context_text") or "")[:1600],
                    "hit_child_ids": list(item.get("hit_child_ids") or [])[:12],
                    "context_is_evidence": False,
                }
                for item in gateway_parent_contexts[:4]
                if str(item.get("context_text") or "").strip()
            ],
        }
        selected_hits, rerank_meta = _select_hits_with_rerank(
            settings=settings,
            runtime_options=state.get("runtime_options") or {},
            query=query,
            hits=hits,
            rerank_input=rerank_input,
        )
        if not selected_hits:
            selected_hits = hits[:6]
        selected_hits = _ensure_source_coverage(
            selected_hits,
            hits,
            medication=target_medication,
            query_terms=query_terms,
            min_case_hits=1 if f_case_hits else 0,
            min_kb_hits=2 if len(f_kb_hits) >= 2 else (1 if f_kb_hits else 0),
        )
        selected_hits.sort(
            key=lambda row: (
                _source_specificity_score(
                    row,
                    source=str(row.get("_evidence_source") or row.get("source_scope") or "").lower(),
                    medication=target_medication,
                    query_terms=query_terms,
                )
                + float(row.get("_adjusted_score", 0.0))
            ),
            reverse=True,
        )
        selected_hits = selected_hits[:8]

        asset_candidates = _asset_source_ref_candidates(finding)
        if finding.get("requires_structured_kb_evidence"):
            # Deterministic PPI rules must not turn a topically similar search
            # result into rule authority. Structured source refs remain in
            # asset_candidates; ordinary retrieval contributes case cells only.
            selected_hits = _filter_hits_for_structured_authority(finding, selected_hits)
        _append_evidence_candidates(finding, selected_hits)
        trace_hits = _dedupe_trace_hits(selected_hits + asset_candidates)
        evidence_source = _evidence_source_with_asset_candidates(
            _evidence_source_from_hits(selected_hits),
            asset_candidates,
        )
        kb_selected_docs = {
            _doc_title_key(str(item.get("doc_title") or ""))
            for item in trace_hits
            if str(item.get("_evidence_source") or item.get("source_scope") or "").lower() == "kb"
            and _doc_title_key(str(item.get("doc_title") or ""))
        }
        kb_available_docs = {
            _doc_title_key(str(item.get("doc_title") or ""))
            for item in hits
            if item.get("_evidence_source") == "kb" and _doc_title_key(str(item.get("doc_title") or ""))
        }
        kb_available_docs.update(kb_selected_docs)
        trace_entry = {
            "finding_id": finding_id,
            "query": query,
            "evidence_source": evidence_source,
            "retrieval_path": retrieval_path,
            "kb_scope": f_kb_scope,
            "skill_kb_binding_count": f_kb_binding_count,
            "skill_kb_hit_count": len(f_kb_hits),
            "vector_backend": settings.vector_backend,
            "kb_noisy_filtered_count": kb_noisy_filtered_count,
            "candidate_chunk_ids": [item.get("chunk_id") or item.get("source_chunk_id") for item in trace_hits],
            "case_candidate_count": len([item for item in trace_hits if item.get("_evidence_source") == "case"]),
            "kb_candidate_count": len([item for item in trace_hits if str(item.get("_evidence_source") or item.get("source_scope") or "").lower() == "kb"]),
            "kb_selected_doc_count": len(kb_selected_docs),
            "kb_available_doc_count": len(kb_available_docs),
            "asset_source_ref_candidate_count": len(asset_candidates),
            "asset_source_refs_injected": bool(asset_candidates),
            "kb_medication_specific_count": len(
                [
                    item
                    for item in trace_hits
                    if str(item.get("_evidence_source") or item.get("source_scope") or "").lower() == "kb"
                    and (
                        target_medication
                        and any(
                            token.lower() in _normalize_text(str(item.get("text") or "")).lower()
                            for token in _medication_aliases(target_medication)
                        )
                    )
                ]
            ),
            "rerank_rationale": rerank_meta.get("rationale", ""),
            "rerank_backend": rerank_meta.get("backend", "unknown"),
            "rerank_strategy": rerank_meta.get("strategy", "unknown"),
            "rerank_llm_fallback_used": bool(rerank_meta.get("llm_fallback_used")),
            "rerank_error": rerank_meta.get("error", ""),
            "cross_domain_count": cross_domain_count,
            "domain_profile_confidence": dp.confidence if dp else None,
            "case_fallback_used": case_fallback_used,
            "case_fallback_query": case_fallback_query if case_fallback_used else "",
            "linearrag_used": _linearrag_used,
            "linearrag_fallback_reason": _linearrag_fallback_reason,
            "retrieval_contract_version": gateway_trace.get("retrieval_contract_version"),
            "authorization_scope_hash": gateway_trace.get("authorization_scope_hash"),
            "retrieval_receipt": gateway_receipt,
            **({"linearrag_general_shadow": _linearrag_general_shadow} if _linearrag_general_shadow else {}),
        }
        return finding, selected_hits, trace_entry

    # --- Parallel per-finding retrieval ---
    if findings:
        max_workers = min(6, len(findings))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(_retrieve_for_finding, finding, idx): idx
                for idx, finding in enumerate(findings)
            }
            results_by_index: dict[int, tuple[dict, list, dict]] = {}
            for future in as_completed(futures):
                idx = futures[future]
                try:
                    results_by_index[idx] = future.result()
                except Exception as exc:
                    # Single finding retrieval failure should not terminate the batch
                    import logging
                    logging.getLogger(__name__).warning(
                        "retrieve_evidence failed for finding[%d]: %s", idx, exc
                    )
                    if isinstance(exc, DocumentRetrievalGatewayError):
                        state.setdefault("flags", {})["blocked"] = True
                        state.setdefault("errors", []).append({
                            "node": "retrieve_evidence",
                            "message": str(exc),
                        })
                    # Keep original finding and any engine-supplied evidence candidates.
                    original = findings[idx]
                    ensure_finding_id(original, index=idx + 1)
                    original.setdefault("_evidence_candidates", [])
                    results_by_index[idx] = (
                        original,
                        [],
                        {
                            "finding_id": original.get("finding_id"),
                            "query": "",
                            "evidence_source": "error",
                            "candidate_chunk_ids": [],
                            "rerank_rationale": f"retrieval failed: {type(exc).__name__}",
                        },
                    )

        # Collect results in original finding order
        for idx in range(len(findings)):
            finding, selected_hits, trace_entry = results_by_index[idx]
            state["findings"][idx] = finding
            trace.append(trace_entry)

    if trace:
        coverage_low_ids: list[str] = []
        for item in trace:
            source = str(item.get("evidence_source") or "").lower()
            if source in {"skipped", "error"}:
                continue
            binding_count = int(item.get("skill_kb_binding_count") or 0)
            kb_hits = int(item.get("skill_kb_hit_count") or 0)
            if binding_count > 0 and kb_hits == 0:
                fid = str(item.get("finding_id") or "").strip()
                if fid:
                    coverage_low_ids.append(fid)
        if coverage_low_ids:
            state.setdefault("warnings", []).append(
                {
                    "node": "retrieve_evidence",
                    "type": "evidence_coverage_low",
                    "severity": "medium",
                    "message": (
                        f"skill_kb_bindings>0 but skill_kb_hits=0 for "
                        f"{len(coverage_low_ids)} findings"
                    ),
                    "finding_count": len(coverage_low_ids),
                    "finding_ids": coverage_low_ids[:20],
                }
            )

    if not trace:
        state.setdefault("flags", {})["insufficient_info"] = True

    state["retrieval_trace"] = trace
    return state
