from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.services.knowledge_item_service import (
    SOURCE_GROUNDING_RAW_COVERAGE_FLOOR,
    analyze_source_grounding_text,
    build_approved_source_grounding_candidates,
    score_source_grounding_text,
)
from app.skills_runtime.structured_asset_provenance import quote_hash


EXCLUDED_SOURCE_ROLES = {"bibliography", "author", "metadata", "publication_metadata", "reference"}
CASE_TYPES = {
    "missing_knowledge",
    "knowledge_claim_incorrect",
    "citation_mismatch",
    "source_structure_error",
    "answer_synthesis_error",
    "outside_document",
}
RAW_ROLE_PRIOR = {
    "recommendation": 30,
    "explanatory_body": 15,
    "definition": 10,
    "table_candidate": 10,
    "clinical_question": 5,
    "other": 0,
}
DIRECT_SOURCE_ROLES = {"recommendation", "explanatory_body", "definition", "table_candidate"}
SOURCE_GROUNDING_RAW_SCORER_VERSION = "source_grounding_raw_v3_context"
RAW_REQUIRED_CONTEXT_COVERAGE_FLOOR = 0.60
RAW_ACTION_FACETS = {
    "剂量", "方案", "调整", "加量", "速度", "监测", "治疗", "用药", "使用", "路径", "时机",
    "评估", "选择", "避免", "减少", "增加", "处理", "说明", "关注", "检查", "服用", "指标",
    "怎样", "通过", "出现", "关系", "影响", "前应", "相对",
}


def _source_key(kind: str, payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:32]
    return f"{kind}_{digest}"


def _approved_source_ref(item_id: Any, ref: dict[str, Any], *, version_id: Any = None) -> dict[str, Any]:
    copied = dict(ref)
    identity = {
        "item_id": str(item_id or ""),
        "source_chunk_id": str(ref.get("source_chunk_id") or ""),
        "quote_hash": str(ref.get("quote_hash") or ""),
        "page_no": ref.get("page_no"),
    }
    if version_id:
        identity["version_id"] = str(version_id)
    copied["source_key"] = _source_key(
        "approved",
        identity,
    )
    return copied


def _raw_source_match(match: dict[str, Any]) -> dict[str, Any]:
    copied = dict(match)
    copied["source_key"] = _source_key(
        "raw",
        {
            "block_id": str(match.get("block_id") or ""),
            "raw_text_hash": str(match.get("raw_text_hash") or ""),
            "page_no": match.get("page_no"),
        },
    )
    return copied


def attach_document_answer_source_keys(answer: dict[str, Any]) -> dict[str, Any]:
    """Add deterministic source identities to new and legacy stored answers."""
    copied = dict(answer)
    citations: list[dict[str, Any]] = []
    for citation in answer.get("knowledge_citations") or []:
        if not isinstance(citation, dict):
            continue
        citation_copy = dict(citation)
        item_id = citation.get("item_id")
        citation_copy["source_refs"] = [
            _approved_source_ref(item_id, ref)
            for ref in citation.get("source_refs") or []
            if isinstance(ref, dict)
        ]
        citations.append(citation_copy)
    copied["knowledge_citations"] = citations
    copied["raw_block_matches"] = [
        _raw_source_match(match)
        for match in answer.get("raw_block_matches") or []
        if isinstance(match, dict)
    ]
    document_groups: list[dict[str, Any]] = []
    for group in answer.get("document_groups") or []:
        if not isinstance(group, dict):
            continue
        group_copy = dict(group)
        group_citations: list[dict[str, Any]] = []
        for citation in group.get("knowledge_citations") or []:
            if not isinstance(citation, dict):
                continue
            citation_copy = dict(citation)
            item_id = citation.get("item_id")
            citation_copy["source_refs"] = [
                _approved_source_ref(item_id, ref, version_id=group.get("version_id"))
                for ref in citation.get("source_refs") or []
                if isinstance(ref, dict)
            ]
            group_citations.append(citation_copy)
        group_copy["knowledge_citations"] = group_citations
        document_groups.append(group_copy)
    if document_groups:
        copied["document_groups"] = document_groups
    return copied


def _is_raw_action_facet(value: str) -> bool:
    variants = _raw_context_variants(value)
    if any(variant in RAW_ACTION_FACETS for variant in variants):
        return True
    return any(
        variant == f"{action}{suffix}"
        for variant in variants
        for action in RAW_ACTION_FACETS
        for suffix in ("会", "时", "后", "前")
    )


def _raw_context_variants(value: str) -> set[str]:
    values = {value}
    stripped = re.sub(r"^[与和在]", "", value)
    stripped = re.sub(r"[吗呢]$", "", stripped)
    if stripped:
        values.add(stripped)
    return values


def _loads(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return fallback


def _compact_quote(value: Any, limit: int = 360) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _margin_signature(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    normalized = re.sub(r"\s+", " ", normalized).strip().lower()
    if not normalized or len(normalized) > 120:
        return ""
    if re.search(r"推荐\s*意见|临\s*床\s*问\s*题|\b(?:mg|g|ml|mmol|μg|ug)/?", normalized, re.IGNORECASE):
        return ""
    normalized = re.sub(r"(?<![a-z\u4e00-\u9fff])\d+(?![a-z\u4e00-\u9fff])", "#", normalized)
    return normalized if len(normalized) >= 4 else ""


def _page_margin_lines(blocks: list[dict[str, Any]]) -> tuple[dict[int, set[str]], set[str]]:
    by_page: dict[int, list[dict[str, Any]]] = {}
    for block in blocks:
        page_no = int(block.get("page_no") or 0)
        if page_no > 0:
            by_page.setdefault(page_no, []).append(block)
    page_lines: dict[int, set[str]] = {}
    signature_pages: dict[str, set[int]] = {}
    for page_no, page_blocks in by_page.items():
        ordered = sorted(page_blocks, key=lambda row: (int(row.get("raw_start_offset") or 0), str(row.get("block_id") or "")))
        lines = [line.strip() for line in "".join(str(row.get("text") or "") for row in ordered).splitlines() if line.strip()]
        margins = lines[:3] + lines[-3:]
        page_lines[page_no] = set(margins)
        for line in margins:
            signature = _margin_signature(line)
            if signature:
                signature_pages.setdefault(signature, set()).add(page_no)
    minimum_pages = max(3, math.ceil(len(by_page) * 0.30))
    repeated = {signature for signature, pages in signature_pages.items() if len(pages) >= minimum_pages}
    return page_lines, repeated


def _mask_repeated_margins(
    block: dict[str, Any],
    page_lines: dict[int, set[str]],
    repeated_signatures: set[str],
) -> tuple[str, list[str]]:
    text = str(block.get("text") or "")
    lines = text.splitlines()
    page_no = int(block.get("page_no") or 0)
    margins = page_lines.get(page_no, set())
    masked: list[str] = []
    kept: list[str] = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        signature = _margin_signature(stripped)
        at_block_margin = index < 3 or index >= max(0, len(lines) - 3)
        if at_block_margin and stripped in margins and signature in repeated_signatures:
            masked.append("masked_repeated_header" if index < 3 else "masked_repeated_footer")
            continue
        kept.append(line)
    return "\n".join(kept), sorted(set(masked))


def _source_grounding_windows(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", str(text or "")).replace("\r\n", "\n").replace("\r", "\n")
    normalized = re.sub(r"\n{2,}", "\n\n", normalized)
    normalized = re.sub(r"(?<!\n)\n(?!\n)", " ", normalized)
    fragments = [part.strip() for part in re.split(r"[。！？；!?;]|\n\n+", normalized) if part.strip()]
    windows: list[str] = []
    current = ""
    for fragment in fragments:
        if len(fragment) > 240:
            if current:
                windows.append(current)
                current = ""
            windows.extend(fragment[index : index + 240] for index in range(0, len(fragment), 120) if fragment[index : index + 240])
            continue
        candidate = f"{current} {fragment}".strip() if current else fragment
        if len(candidate) <= 240:
            current = candidate
        else:
            windows.append(current)
            current = fragment
    if current:
        windows.append(current)
    return windows or ([normalized.strip()] if normalized.strip() else [])


def _raw_block_match(query_analysis: Any, block: dict[str, Any], clean_text: str) -> dict[str, Any] | None:
    required_context = [
        group
        for group in query_analysis.terms
        if group.clinical_anchor and not _is_raw_action_facet(group.primary)
    ]
    required_weight = sum(group.weight for group in required_context)
    best: dict[str, Any] | None = None
    for index, window in enumerate(_source_grounding_windows(clean_text)):
        details = score_source_grounding_text(
            query_analysis,
            window,
            coverage_floor=SOURCE_GROUNDING_RAW_COVERAGE_FLOOR,
        )
        if not details["admitted"]:
            continue
        matched_topic_facets = [
            group for group in details["matched_anchors"] if not _is_raw_action_facet(group.primary)
        ]
        if not matched_topic_facets:
            continue
        candidate_normalized = details["candidate_analysis"].normalized_text
        matched_keys = {(group.primary, group.origin) for group in matched_topic_facets}
        matched_required = [
            group
            for group in required_context
            if (group.primary, group.origin) in matched_keys
            or any(variant and variant in candidate_normalized for variant in _raw_context_variants(group.primary))
        ]
        matched_required_weight = sum(group.weight for group in matched_required)
        required_context_coverage = (
            matched_required_weight / required_weight if required_weight else 0.0
        )
        if required_context_coverage < RAW_REQUIRED_CONTEXT_COVERAGE_FLOOR:
            continue
        analyzed_window_weight = sum(
            group.weight for group in details["candidate_analysis"].terms if group.weight > 0
        )
        density = min(20.0, 20.0 * details["matched_weight"] / max(1.0, analyzed_window_weight))
        candidate = {
            **details,
            "window": window,
            "window_index": index,
            "density": density,
            "matched_topic_facets": matched_topic_facets,
            "matched_required_context": matched_required,
            "required_context_coverage": required_context_coverage,
            "required_context_weight": required_weight,
        }
        if best is None or (candidate["coverage"], candidate["density"], -index) > (
            best["coverage"], best["density"], -best["window_index"]
        ):
            best = candidate
    if best is None:
        return None
    role = str(block.get("source_role") or "").lower()
    compact = re.sub(r"\s+", "", clean_text)
    block_penalty = (25 if re.search(r"小结|推荐意见汇总", compact) else 0) + (20 if len(compact) > 1200 else 0)
    score = (
        100 * best["coverage"]
        + best["density"]
        + RAW_ROLE_PRIOR.get(role, 0)
        + (5 if best["exact_phrase"] else 0)
        - block_penalty
    )
    direct = (
        role in DIRECT_SOURCE_ROLES
        and best["coverage"] >= 0.50
        and len({group.primary for group in best["matched_anchors"]}) >= 2
        and bool(best["matched_topic_facets"])
        and best["required_context_coverage"] >= RAW_REQUIRED_CONTEXT_COVERAGE_FLOOR
    )
    return {**best, "score": score, "locator_quality": "direct" if direct else "topic_only", "block_penalty": block_penalty}


def search_run_structural_blocks(run_dir: Path, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
    packet_path = run_dir / "structural_packet.json"
    scope_path = run_dir / "scope_contract.json"
    if not packet_path.is_file() or not scope_path.is_file():
        return []
    packet = json.loads(packet_path.read_text(encoding="utf-8"))
    scope = json.loads(scope_path.read_text(encoding="utf-8"))
    selected = set(scope.get("selected_structure_node_ids") or [])
    structure_path = run_dir / "structure_map.json"
    structure = json.loads(structure_path.read_text(encoding="utf-8")) if structure_path.is_file() else {}
    allowed_blocks: set[str] = set()
    for node in structure.get("nodes") or []:
        if selected and node.get("structure_node_id") not in selected:
            continue
        allowed_blocks.update(str(value) for value in node.get("structural_block_ids") or [])
    query_analysis = analyze_source_grounding_text(query)
    if not query_analysis.terms:
        return []
    blocks = list(packet.get("blocks") or [])
    page_lines, repeated_signatures = _page_margin_lines(blocks)
    scored: list[tuple[int, float, str, dict[str, Any]]] = []
    for block in blocks:
        block_id = str(block.get("block_id") or "")
        role = str(block.get("source_role") or "").lower()
        if not block_id or (allowed_blocks and block_id not in allowed_blocks) or role in EXCLUDED_SOURCE_ROLES:
            continue
        clean_text, masked_margins = _mask_repeated_margins(block, page_lines, repeated_signatures)
        match = _raw_block_match(query_analysis, block, clean_text)
        if match is None:
            continue
        matched_terms = sorted(group.primary for group in match["matched_groups"])
        scored.append(
            (
                0 if match["locator_quality"] == "direct" else 1,
                -float(match["score"]),
                block_id,
                {
                    "block_id": block_id,
                    "source_role": role,
                    "page_no": block.get("page_no"),
                    "locator": block.get("locator"),
                    "raw_text_hash": block.get("raw_text_hash"),
                    "quote_text": str(block.get("text") or "")[:1200],
                    "matched_excerpt": match["window"],
                    "score": round(float(match["score"]), 3),
                    "locator_quality": match["locator_quality"],
                    "masked_margin_roles": masked_margins,
                    "match_strength": {
                        "matched_unit_count": len(matched_terms),
                        "query_unit_count": len(query_analysis.terms),
                        "coverage": round(float(match["coverage"]), 3),
                        "matched_terms": matched_terms,
                        "matched_topic_facets": sorted(group.primary for group in match["matched_topic_facets"]),
                        "matched_required_context": sorted(group.primary for group in match["matched_required_context"]),
                        "required_context_coverage": round(float(match["required_context_coverage"]), 3),
                        "best_window_density": round(float(match["density"]), 3),
                        "block_penalty": match["block_penalty"],
                        "analyzer_version": query_analysis.analyzer_version,
                        "scorer_version": SOURCE_GROUNDING_RAW_SCORER_VERSION,
                    },
                },
            )
        )
    scored.sort(key=lambda value: (value[0], value[1], value[2]))
    return [_raw_source_match(value[3]) for value in scored[: max(0, int(limit))]]


def build_document_grounded_answer(conn: Any, context: dict[str, Any], question: str, run_dir: Path) -> dict[str, Any]:
    collection_id = str(context.get("collection_id") or "")
    approved = build_approved_source_grounding_candidates(conn, collection_id, query=question, limit=5)
    raw_matches = search_run_structural_blocks(run_dir, question, limit=5)
    if approved:
        lines = ["根据这份文档中已经审核批准的知识："]
        citations: list[dict[str, Any]] = []
        for index, item in enumerate(approved, start=1):
            lines.append(f"{index}. {item.get('claim_text')} [{index}]")
            source_refs = [
                _approved_source_ref(item.get("item_id"), ref)
                for ref in item.get("source_refs") or []
                if isinstance(ref, dict)
            ]
            first_ref = next((ref for ref in source_refs if ref.get("quote_text")), {})
            if first_ref:
                page = first_ref.get("page_no") or "-"
                lines.append(f"   原文（第 {page} 页）：“{_compact_quote(first_ref.get('quote_text'))}”")
            citations.append(
                {
                    "item_id": item.get("item_id"),
                    "claim_text": item.get("claim_text"),
                    "review_status": item.get("review_status"),
                    "source_refs": source_refs,
                }
            )
        lines.append("\n以上内容仅表示该文档的已审知识，不替代患者个体化临床判断。")
        return {
            "answer_status": "covered_by_approved_knowledge",
            "answer_markdown": "\n".join(lines),
            "knowledge_citations": citations,
            "raw_block_matches": [],
            "limitations": [],
        }
    if raw_matches:
        excerpts = [
            f"- 第 {match.get('page_no') or '-'} 页：{_compact_quote(match.get('matched_excerpt') or match.get('quote_text'), 180)}"
            for match in raw_matches[:1]
        ]
        return {
            "answer_status": "possible_distillation_gap",
            "answer_markdown": "已审核知识中没有找到足以回答该问题的内容，但原文存在可能相关段落。这可能是蒸馏遗漏，需要审核人员确认；以下原文仅用于定位，不作为正式答案。\n\n" + "\n".join(excerpts),
            "knowledge_citations": [],
            "raw_block_matches": raw_matches,
            "limitations": ["gap_detection_is_heuristic", "raw_source_not_approved_knowledge"],
        }
    return {
        "answer_status": "not_found_in_document",
        "answer_markdown": "当前版本未检索到足够依据。这不代表文档一定没有相关内容；可换一种说法重试，或标记为可能遗漏。",
        "knowledge_citations": [],
        "raw_block_matches": [],
        "absence_proven": False,
        "answer_interpretation": "no_match_not_document_absence",
        "retrieval_limitations": ["lexical_paraphrase_recall_not_proven"],
        "limitations": ["document_scope_only", "lexical_paraphrase_recall_not_proven"],
        "safe_actions": ["rephrase_question", "report_possible_omission"],
    }


def build_multi_document_grounded_answer(
    conn: Any,
    context: dict[str, Any],
    question: str,
    *,
    per_document_limit: int = 3,
    total_limit: int = 10,
) -> dict[str, Any]:
    documents = context.get("documents")
    if context.get("context_type") != "distilled_document_set_qa" or not isinstance(documents, list):
        raise ValueError("document_set_context_invalid")
    groups: list[dict[str, Any]] = []
    remaining = max(0, int(total_limit))
    for document in documents:
        if remaining <= 0 or not isinstance(document, dict):
            break
        limit = min(max(0, int(per_document_limit)), remaining)
        approved = build_approved_source_grounding_candidates(
            conn,
            str(document.get("collection_id") or ""),
            query=question,
            limit=limit,
        )
        if not approved:
            continue
        citations: list[dict[str, Any]] = []
        for item in approved[:limit]:
            source_refs = [
                _approved_source_ref(
                    item.get("item_id"),
                    ref,
                    version_id=document.get("version_id"),
                )
                for ref in item.get("source_refs") or []
                if isinstance(ref, dict)
            ]
            if not source_refs:
                continue
            citations.append(
                {
                    "item_id": item.get("item_id"),
                    "claim_text": item.get("claim_text"),
                    "review_status": item.get("review_status"),
                    "source_refs": source_refs,
                }
            )
        if not citations:
            continue
        groups.append(
            {
                "document_id": document.get("document_id"),
                "document_title": document.get("document_title") or document.get("source_title"),
                "version_id": document.get("version_id"),
                "version_number": document.get("version_number"),
                "knowledge_citations": citations,
            }
        )
        remaining -= len(citations)

    if groups:
        lines = ["根据所选文档中已经审核批准的知识："]
        for group in groups:
            lines.append(f"\n{group.get('document_title') or '未命名文档'} · v{group.get('version_number') or '-'}")
            for index, citation in enumerate(group["knowledge_citations"], start=1):
                lines.append(f"{index}. {citation.get('claim_text')}")
        notice = None
        if len(groups) >= 2:
            notice = "以下内容来自多份独立文档，各来源的适用条件和表述可能不同；系统未自动合并或裁决差异。"
            lines.append(f"\n{notice}")
        return {
            "answer_status": "covered_by_approved_multi_document_knowledge",
            "answer_markdown": "\n".join(lines),
            "knowledge_citations": [],
            "document_groups": groups,
            "raw_block_matches": [],
            "multi_source_notice": notice,
            "limitations": ["approved_knowledge_only", "no_cross_document_synthesis"],
        }
    return {
        "answer_status": "not_found_in_selected_documents",
        "answer_markdown": "当前所选文档的已审核知识中未检索到足够依据。这不代表这些文档一定没有相关内容；可换一种说法重试。",
        "knowledge_citations": [],
        "document_groups": [],
        "raw_block_matches": [],
        "absence_proven": False,
        "answer_interpretation": "no_match_not_document_absence",
        "limitations": ["selected_document_scope_only", "lexical_paraphrase_recall_not_proven"],
        "safe_actions": ["rephrase_question", "change_selected_documents"],
    }


def _normalized_source_text(value: Any) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def _raw_text_hash(value: Any) -> str:
    return "sha256:" + hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def _scoped_structural_blocks(run_dir: Path) -> dict[str, dict[str, Any]]:
    packet_path = run_dir / "structural_packet.json"
    structure_path = run_dir / "structure_map.json"
    scope_path = run_dir / "scope_contract.json"
    if not packet_path.is_file() or not structure_path.is_file() or not scope_path.is_file():
        return {}
    packet = json.loads(packet_path.read_text(encoding="utf-8"))
    structure = json.loads(structure_path.read_text(encoding="utf-8"))
    scope = json.loads(scope_path.read_text(encoding="utf-8"))
    selected = set(scope.get("selected_structure_node_ids") or [])
    allowed: set[str] = set()
    for node in structure.get("nodes") or []:
        if selected and node.get("structure_node_id") not in selected:
            continue
        allowed.update(str(value) for value in node.get("structural_block_ids") or [])
    result: dict[str, dict[str, Any]] = {}
    for block in packet.get("blocks") or []:
        block_id = str(block.get("block_id") or "")
        role = str(block.get("source_role") or "").lower()
        if not block_id or (allowed and block_id not in allowed) or role in EXCLUDED_SOURCE_ROLES:
            continue
        result[block_id] = block
    return result


def load_document_answer_source(
    conn: Any,
    *,
    session_id: str,
    message_id: str,
    source_key: str,
    run_dir: Path,
) -> dict[str, Any]:
    message = fetch_one(
        conn,
        "SELECT artifact_json FROM chat_messages WHERE message_id=%s AND session_id=%s AND role='assistant'",
        (message_id, session_id),
    )
    if not message:
        raise ValueError("document_chat_message_not_found")
    artifact = _loads(message.get("artifact_json"), {})
    answer = artifact.get("document_grounded_answer") if isinstance(artifact, dict) else None
    if not isinstance(answer, dict):
        raise ValueError("document_grounded_answer_required")
    answer = attach_document_answer_source_keys(answer)

    blocks = _scoped_structural_blocks(run_dir)
    for citation in answer.get("knowledge_citations") or []:
        item_id = str(citation.get("item_id") or "")
        for ref in citation.get("source_refs") or []:
            if not isinstance(ref, dict) or str(ref.get("source_key") or "") != source_key:
                continue
            expected_key = _approved_source_ref(item_id, ref)["source_key"]
            if expected_key != source_key:
                raise ValueError("document_source_identity_mismatch")
            quote_text = str(ref.get("quote_text") or "")
            if not quote_text or quote_hash(quote_text) != str(ref.get("quote_hash") or ""):
                raise ValueError("document_source_hash_mismatch")
            block = blocks.get(str(ref.get("source_chunk_id") or ""))
            if block:
                block_text = str(block.get("text") or "")
                stored_hash = str(block.get("raw_text_hash") or "")
                if stored_hash and _raw_text_hash(block_text) != stored_hash:
                    raise ValueError("document_source_hash_mismatch")
                if _normalized_source_text(quote_text) in _normalized_source_text(block_text):
                    return {
                        "source_key": source_key,
                        "source_kind": "approved_evidence",
                        "trust_label": "原文证据",
                        "source_text": block_text,
                        "complete_block_available": True,
                        "page_no": block.get("page_no") or ref.get("page_no"),
                        "paragraph_id": block.get("paragraph_id") or ref.get("paragraph_id"),
                        "locator": block.get("locator") or ref.get("section"),
                        "source_role": block.get("source_role"),
                        "quote_hash": ref.get("quote_hash"),
                    }
            return {
                "source_key": source_key,
                "source_kind": "approved_evidence",
                "trust_label": "原文证据",
                "source_text": quote_text,
                "complete_block_available": False,
                "page_no": ref.get("page_no"),
                "paragraph_id": ref.get("paragraph_id"),
                "locator": ref.get("section"),
                "quote_hash": ref.get("quote_hash"),
            }

    for match in answer.get("raw_block_matches") or []:
        if not isinstance(match, dict) or str(match.get("source_key") or "") != source_key:
            continue
        expected_key = _raw_source_match(match)["source_key"]
        if expected_key != source_key:
            raise ValueError("document_source_identity_mismatch")
        block = blocks.get(str(match.get("block_id") or ""))
        if not block:
            raise ValueError("document_source_not_found")
        block_text = str(block.get("text") or "")
        raw_hash = _raw_text_hash(block_text)
        if raw_hash != str(block.get("raw_text_hash") or "") or raw_hash != str(match.get("raw_text_hash") or ""):
            raise ValueError("document_source_hash_mismatch")
        return {
            "source_key": source_key,
            "source_kind": "raw_locator",
            "trust_label": "原文定位（待审核）",
            "source_text": block_text,
            "complete_block_available": True,
            "page_no": block.get("page_no"),
            "paragraph_id": block.get("paragraph_id"),
            "locator": block.get("locator"),
            "source_role": block.get("source_role"),
            "raw_text_hash": raw_hash,
        }
    raise ValueError("document_source_not_found")


def create_remediation_case(
    conn: Any,
    *,
    context: dict[str, Any],
    session_id: str,
    message_id: str,
    case_type: str,
    note: str,
    reported_by: str,
) -> dict[str, Any]:
    if case_type not in CASE_TYPES:
        raise ValueError("remediation_case_type_invalid")
    message = fetch_one(
        conn,
        "SELECT content, artifact_json FROM chat_messages WHERE message_id = %s AND session_id = %s AND role = 'assistant'",
        (message_id, session_id),
    )
    if not message:
        raise ValueError("document_chat_message_not_found")
    artifact = _loads(message.get("artifact_json"), {})
    answer = artifact.get("document_grounded_answer") if isinstance(artifact, dict) else {}
    if not isinstance(answer, dict):
        answer = {}
    case_id = str(uuid.uuid4())
    now = utc_now_iso()
    item_ids = [str(value.get("item_id")) for value in answer.get("knowledge_citations") or [] if value.get("item_id")]
    source_hashes = [
        str(ref.get("quote_hash"))
        for value in answer.get("knowledge_citations") or []
        for ref in value.get("source_refs") or []
        if ref.get("quote_hash")
    ]
    block_ids = [str(value.get("block_id")) for value in answer.get("raw_block_matches") or [] if value.get("block_id")]
    question_row = fetch_one(
        conn,
        "SELECT content FROM chat_messages WHERE session_id = %s AND role = 'user' AND seq < (SELECT seq FROM chat_messages WHERE message_id = %s) ORDER BY seq DESC LIMIT 1",
        (session_id, message_id),
    ) or {}
    question_hash = "sha256:" + hashlib.sha256(str(question_row.get("content") or "").encode("utf-8")).hexdigest()
    execute(
        conn,
        """
        INSERT INTO document_distillation_remediation_cases(
          case_id, run_id, collection_id, version_id, chat_session_id, chat_message_id,
          case_type, status, question_hash, answer_status, item_ids_json,
          source_ref_hashes_json, structural_block_ids_json, context_json,
          note, reported_by, created_at, updated_at
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,'reported',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            case_id,
            context.get("run_id"),
            context.get("collection_id"),
            context.get("version_id"),
            session_id,
            message_id,
            case_type,
            question_hash,
            answer.get("answer_status"),
            json.dumps(item_ids),
            json.dumps(source_hashes),
            json.dumps(block_ids),
            json.dumps({"scope_hash": context.get("scope_hash"), "source_manifest_id": context.get("source_manifest_id")}),
            note,
            reported_by,
            now,
            now,
        ),
    )
    return {"case_id": case_id, "case_type": case_type, "status": "reported", "created_at": now}


def _feedback_payload(row: dict[str, Any] | None) -> dict[str, Any]:
    if not row:
        return {"reaction": None, "status": "cancelled", "issue_type": None, "note": "", "remediation_case_id": None}
    return {
        "feedback_id": row.get("feedback_id"),
        "reaction": row.get("reaction"),
        "status": row.get("status"),
        "issue_type": row.get("issue_type"),
        "note": row.get("note") or "",
        "remediation_case_id": row.get("remediation_case_id"),
        "updated_at": row.get("updated_at"),
    }


def list_document_message_feedback(conn: Any, *, session_id: str, reported_by: str) -> dict[str, dict[str, Any]]:
    rows = fetch_all(
        conn,
        """SELECT feedback_id,chat_message_id,reaction,issue_type,note,remediation_case_id,status,updated_at
           FROM document_chat_message_feedback
           WHERE chat_session_id=%s AND reported_by=%s""",
        (session_id, reported_by),
    )
    return {str(row["chat_message_id"]): _feedback_payload(row) for row in rows}


def _dismiss_feedback_case(conn: Any, case_id: Any, *, reported_by: str, reason: str, now: str) -> None:
    if not case_id:
        return
    execute(
        conn,
        """UPDATE document_distillation_remediation_cases
           SET status='dismissed',resolved_by=%s,disposition_note=%s,updated_at=%s
           WHERE case_id=%s AND status IN ('reported','triaged','deferred_for_repair','blocked')""",
        (reported_by, reason, now, str(case_id)),
    )


def set_document_message_feedback(
    conn: Any,
    *,
    context: dict[str, Any],
    session_id: str,
    message_id: str,
    reaction: str,
    case_type: str | None,
    note: str,
    reported_by: str,
) -> dict[str, Any]:
    if reaction not in {"up", "down", "none"}:
        raise ValueError("document_feedback_reaction_invalid")
    if reaction == "down" and case_type not in CASE_TYPES:
        raise ValueError("remediation_case_type_invalid")
    message = fetch_one(
        conn,
        "SELECT artifact_json FROM chat_messages WHERE message_id=%s AND session_id=%s AND role='assistant'",
        (message_id, session_id),
    )
    if not message:
        raise ValueError("document_chat_message_not_found")
    artifact = _loads(message.get("artifact_json"), {})
    if not isinstance(artifact, dict) or not isinstance(artifact.get("document_grounded_answer"), dict):
        raise ValueError("document_grounded_answer_required")

    normalized_note = str(note or "").strip()
    feedback_id = "doc_feedback_" + hashlib.sha256(f"{message_id}|{reported_by}".encode("utf-8")).hexdigest()[:32]
    now = utc_now_iso()
    if reaction != "none":
        execute(
            conn,
            """INSERT INTO document_chat_message_feedback(
                 feedback_id,chat_session_id,chat_message_id,reported_by,reaction,issue_type,note,
                 remediation_case_id,status,created_at,updated_at
               ) VALUES (%s,%s,%s,%s,NULL,NULL,'',NULL,'cancelled',%s,%s)
               ON CONFLICT DO NOTHING""",
            (feedback_id, session_id, message_id, reported_by, now, now),
        )
    existing = fetch_one(
        conn,
        """SELECT * FROM document_chat_message_feedback
           WHERE chat_message_id=%s AND reported_by=%s FOR UPDATE""",
        (message_id, reported_by),
    )
    if reaction == "none" and not existing:
        return _feedback_payload(None)
    if reaction == "none" and existing and existing.get("status") == "cancelled":
        return _feedback_payload(existing)
    if existing and existing.get("status") == "active":
        same_reaction = existing.get("reaction") == reaction
        same_issue = (existing.get("issue_type") or None) == (case_type if reaction == "down" else None)
        same_note = str(existing.get("note") or "") == (normalized_note if reaction == "down" else "")
        if same_reaction and same_issue and same_note:
            return _feedback_payload(existing)

    if existing and existing.get("reaction") == "down" and existing.get("status") == "active":
        _dismiss_feedback_case(
            conn,
            existing.get("remediation_case_id"),
            reported_by=reported_by,
            reason="document feedback changed or cancelled by reporter",
            now=now,
        )

    remediation_case_id: str | None = None
    issue_type: str | None = None
    stored_note = ""
    status = "active"
    stored_reaction: str | None = reaction
    if reaction == "down":
        case = create_remediation_case(
            conn,
            context=context,
            session_id=session_id,
            message_id=message_id,
            case_type=str(case_type),
            note=normalized_note,
            reported_by=reported_by,
        )
        remediation_case_id = str(case["case_id"])
        issue_type = str(case_type)
        stored_note = normalized_note
    elif reaction == "none":
        status = "cancelled"
        stored_reaction = None

    feedback_id = str(existing.get("feedback_id")) if existing else feedback_id
    created_at = str(existing.get("created_at") or now) if existing else now
    execute(
        conn,
        """INSERT INTO document_chat_message_feedback(
             feedback_id,chat_session_id,chat_message_id,reported_by,reaction,issue_type,note,
             remediation_case_id,status,created_at,updated_at
           ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (chat_message_id,reported_by) DO UPDATE SET
             reaction=EXCLUDED.reaction,issue_type=EXCLUDED.issue_type,note=EXCLUDED.note,
             remediation_case_id=EXCLUDED.remediation_case_id,status=EXCLUDED.status,updated_at=EXCLUDED.updated_at""",
        (
            feedback_id,
            session_id,
            message_id,
            reported_by,
            stored_reaction,
            issue_type,
            stored_note,
            remediation_case_id,
            status,
            created_at,
            now,
        ),
    )
    return _feedback_payload(
        {
            "feedback_id": feedback_id,
            "reaction": stored_reaction,
            "issue_type": issue_type,
            "note": stored_note,
            "remediation_case_id": remediation_case_id,
            "status": status,
            "updated_at": now,
        }
    )


def list_remediation_cases(conn: Any, run_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        "SELECT * FROM document_distillation_remediation_cases WHERE run_id = %s ORDER BY created_at DESC",
        (run_id,),
    )


def update_remediation_case(conn: Any, case_id: str, *, status: str, note: str, user_id: str) -> dict[str, Any]:
    if status not in {"triaged", "deferred_for_repair", "dismissed", "blocked"}:
        raise ValueError("remediation_status_invalid")
    now = utc_now_iso()
    execute(
        conn,
        "UPDATE document_distillation_remediation_cases SET status = %s, resolved_by = %s, disposition_note = %s, updated_at = %s WHERE case_id = %s",
        (status, user_id, note, now, case_id),
    )
    row = fetch_one(conn, "SELECT * FROM document_distillation_remediation_cases WHERE case_id = %s", (case_id,))
    if not row:
        raise ValueError("remediation_case_not_found")
    return row
