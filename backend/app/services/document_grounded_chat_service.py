from __future__ import annotations

from app.services.document_figure_text_access import exclude_figure_text_sql

import hashlib
import json
import math
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.llm.client import get_llm_client
from app.llm.model_router import resolve_task_model
from app.services.knowledge_item_service import (
    SOURCE_GROUNDING_RAW_COVERAGE_FLOOR,
    analyze_source_grounding_text,
    score_source_grounding_text,
)
from app.services.document_dual_layer_rag_service import (
    RetrievalProvenanceError,
    keep_retrieval_order,
    resolve_authoritative_retrieval_provenance,
    run_dual_layer_rag,
)
from app.services.document_source_retrieval_service import ensure_document_source_index
from app.services.document_related_evidence_service import build_related_evidence_preview
from app.services.document_structural_qa_adapter import (
    STRUCTURAL_ANSWER_CONTRACT,
    _validate_flow_question_anchor,
    fail_closed_if_prose_used_structure,
    resolve_structural_question_v3 as resolve_structural_question,
    validate_structural_source,
)
from app.services.document_structural_receipt_service import (
    StructuralReceiptError,
    validate_structural_result,
)
from app.services.document_visual_qa_service import (
    VISUAL_PAGE_QA_CONTRACT,
    is_flow_visual_question,
    resolve_visual_page_question,
    validate_visual_page_source,
)
from app.skills_runtime.structured_asset_provenance import quote_hash


DOCUMENT_MODEL_GENERAL_TASK = "document_model_general_answer"


class DocumentModelGeneralResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer_text: str = ""
    uncertainty_note: str = ""


def build_document_model_general_answer(
    question: str,
    *,
    actor_user_id: str,
    source_user_message_id: str,
    previous_questions: list[str] | None = None,
    strict_route: bool = False,
    chat_session_id: str | None = None,
) -> dict[str, Any]:
    """Generate a separately labelled, uncited model-knowledge answer."""

    context = {
        "source_kind": "document_model_general",
        "source_id": str(source_user_message_id or ""),
        "question": str(question or "").strip(),
        "previous_user_questions": previous_questions or [],
    }
    if strict_route:
        from app.core.database import get_conn
        from app.services.llm_registry_service import resolve_provider_for_task

        if not chat_session_id:
            raise ValueError("model_reference_session_required")
        source_context = {"source_kind": "chat_session", "source_id": chat_session_id, "user_id": actor_user_id}
        with get_conn() as conn:
            resolved = resolve_provider_for_task(conn, task_name=DOCUMENT_MODEL_GENERAL_TASK,
                capability="chat", source_context=source_context)
            conn.commit()
        parsed, meta = get_llm_client().call_structured_exact(
            task_name=DOCUMENT_MODEL_GENERAL_TASK, context=context,
            output_model=DocumentModelGeneralResult, resolved=resolved, deterministic=True,
            source_context=source_context)
    else:
        parsed, meta = get_llm_client().call_structured(
            task_name=DOCUMENT_MODEL_GENERAL_TASK,
            context=context,
            output_model=DocumentModelGeneralResult,
            model_override=resolve_task_model(
                DOCUMENT_MODEL_GENERAL_TASK,
                fallback="qwen3.6-27b",
            ),
            deterministic=True,
            response_json_schema=DocumentModelGeneralResult.model_json_schema(),
        )
    result = DocumentModelGeneralResult.model_validate(parsed)
    answer_text = result.answer_text.strip()
    if not answer_text:
        raise ValueError("document_model_general_generation_failed")
    label = "模型通用知识补充（未经当前文献验证）"
    return {
        "answer_status": "model_general_answer",
        "answer_origin": "model_general_knowledge",
        "answerability": "none",
        "answer_text": answer_text,
        "answer_markdown": f"**{label}**\n\n{answer_text}",
        "evidence_tier": "none",
        "knowledge_citations": [],
        "raw_block_matches": [],
        "clarifying_question": "",
        "missing_information": "",
        "limitations": ["model_general_knowledge", "not_verified_by_document"],
        "safe_actions": [],
        "absence_proven": False,
        "answer_interpretation": "model_general_knowledge_only",
        "uncertainty_note": result.uncertainty_note.strip(),
        "audit": {
            "trigger": "user",
            "trigger_user_id": str(actor_user_id or ""),
            "source_user_message_id": str(source_user_message_id or ""),
            "task": DOCUMENT_MODEL_GENERAL_TASK,
            "model_name": meta.get("model_name"),
            "model_id": meta.get("model_id"),
            "prompt_hash": meta.get("prompt_hash"),
            "llm_mode": meta.get("llm_mode"),
        },
    }


EXCLUDED_SOURCE_ROLES = {"bibliography", "author", "metadata", "publication_metadata", "reference"}
CASE_TYPES = {
    "missing_knowledge",
    "knowledge_claim_incorrect",
    "citation_mismatch",
    "source_structure_error",
    "answer_synthesis_error",
    "outside_document",
    "partial_answer",
    "wrong_answer",
    "no_answer",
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
            "run_id": str(match.get("run_id") or ""),
            "projection_id": str(match.get("projection_id") or ""),
            "file_id": str(match.get("file_id") or ""),
            "block_id": str(match.get("block_id") or ""),
            "paragraph_id": str(match.get("paragraph_id") or ""),
            "raw_text_hash": str(match.get("raw_text_hash") or ""),
            "page_no": match.get("page_no"),
        },
    )
    return copied


def _workbench_run_dir(run_id: Any) -> Path | None:
    normalized = str(run_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", normalized) or normalized in {".", ".."}:
        return None
    root = (Path(__file__).resolve().parents[3] / "storage" / "document-distillation-workbench").resolve()
    candidate = (root / normalized).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def attach_document_answer_source_keys(answer: dict[str, Any]) -> dict[str, Any]:
    """Add deterministic source identities to new and legacy stored answers."""
    if str(answer.get("contract_version") or "") in {
        V2_CONTRACT_VERSION,
        "grounded_fact_set/v1",
        STRUCTURAL_ANSWER_CONTRACT,
        VISUAL_PAGE_QA_CONTRACT,
    }:
        # A V2 projection already owns its source identities and pins the
        # document that owns each of them; recomputing legacy identities here
        # would drop that owner and break the persisted keys on reload.
        return dict(answer)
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


V2_CONTRACT_VERSION = "default_agent_kb_decision_v2"
V2_ANSWER_MAX_BYTES = 128 * 1024
ROUTING_TRACE_MAX_BYTES = 4 * 1024
STRUCTURAL_SHADOW_AUDIT_MAX_BYTES = 16 * 1024
MULTI_STRUCTURAL_SHADOW_MAX_DOCUMENTS = 16
V2_PUBLIC_ANSWER_FIELDS = (
    "runtime_limits",
    "contract_version",
    "decision_status",
    "answerability",
    "answer_status",
    "answer_text",
    "answer_markdown",
    "evidence_tier",
    "clarifying_question",
    "missing_information",
    "knowledge_citations",
    "raw_block_matches",
    "related_evidence",
    "document_groups",
    "absence_proven",
    "answer_interpretation",
    "limitations",
    "safe_actions",
    "audit",
    "retrieval_path",
    "retrieval_mode",
    "reranker_applied",
    "retrieval_meta",
    "timings_ms",
    "checked_candidate_ids",
    "fast_checked_candidate_ids",
    "deep_checked_candidate_ids",
    "checked_candidate_count",
    "omitted_candidate_count",
    "routing_trace",
    "structural_shadow_audit",
)
V2_VALIDATION_FAILURE_TEXT = (
    "已检索到候选内容，但证据引用校验未通过。本次未生成可引用答案，请重试。"
)

_OPEN_ENUMERATION_RE = re.compile(r"哪些|有哪些|全部|所有|分别|列出|包括什么")
_EXPLICIT_TABLE_STRUCTURE_RE = re.compile(
    r"表格|表中|表内|第\s*[一二三四五六七八九十0-9-]+\s*表|表\s*\d+|"
    r"单元格|哪一列|哪一行|行列|\btable\b|\brow\b|\bcolumn\b|\bcell\b",
    re.IGNORECASE,
)
_EXPLICIT_FLOW_STRUCTURE_RE = re.compile(
    r"流程图|诊疗流程|治疗流程|处理流程|临床路径|箭头|分支|路径|节点|流转|决策框|"
    r"\bflow(?:chart)?\b|\bpath\b|\bnode\b|\bedge\b",
    re.IGNORECASE,
)
_STRUCTURAL_INTERSECTION_RE = re.compile(r"同时|共同|交集|并且|而且|既.+又|\bAND\b|\bBOTH\b", re.IGNORECASE)
_FLOW_ROOT_PREDICATE_RE = re.compile(r"第一步|起始(?:步骤|节点)|开始(?:步骤|节点)|从哪里开始")
_FLOW_NEXT_PREDICATE_RE = re.compile(r"下一步|之后|后续|分支|流向|走向|箭头")
_FLOW_PATH_PREDICATE_RE = re.compile(r"路径|从.+到")
_STRUCTURAL_ANCHOR_PUNCT_RE = re.compile(
    r"[\s，,。．；;：:？?！!、（）()\[\]{}<>《》「」『』\"'“”‘’/\\|*_—-]+"
)
_ROUTING_TRACE_FIELDS = (
    "retrieved_candidate_count",
    "visible_candidate_count",
    "support_outcome",
    "support_reason_codes",
    "structural_disposition",
    "structural_reason",
    "target_rescue_attempted",
    "target_rescue_applied",
    "target_rescue_added_count",
    "target_rescue_skip_reason",
    "visual_attempted",
    "visual_adopted",
    "visual_reason",
    "final_route",
)
_EVIDENCE_REVIEW_ROUTING_TRACE_FIELDS = (
    "prose_response_mode",
    "answerability_model_attempted",
    "answerability_call_count",
    "structured_retry_count",
    "preview_status",
    "retrieval_elapsed_ms",
    "total_elapsed_ms",
)
EVIDENCE_REVIEW_MESSAGE = (
    "已检索到与问题相关的文献内容，但当前未生成结论性回答。"
    "请结合原文核对，或进一步缩小问题范围。"
)


def _structural_predicate_disposition(
    question: str,
    answer: dict[str, Any],
) -> tuple[str, str]:
    """Apply predicate/cardinality checks to an already replayed answer."""

    if str(answer.get("answerability") or "") != "direct":
        return "terminal", "structural_non_direct"
    question_text = str(question or "")
    explicit_table = bool(_EXPLICIT_TABLE_STRUCTURE_RE.search(question_text))
    explicit_flow = bool(_EXPLICIT_FLOW_STRUCTURE_RE.search(question_text))
    if not explicit_table and not explicit_flow:
        return "rejected", "implicit_structural_direct_not_terminal"
    if explicit_table and explicit_flow:
        return "rejected", "structural_kind_ambiguous"

    expected_kind = "table" if explicit_table else "flow"
    path = str(answer.get("retrieval_path") or "")
    actual_kind = "table" if path.startswith("table_") else "flow" if path.startswith("flow_") else ""
    if actual_kind != expected_kind:
        return "rejected", "structural_kind_source_mismatch"

    receipt = answer.get("structural_receipt")
    if not isinstance(receipt, dict):
        return "rejected", "structural_receipt_missing"
    if str(receipt.get("traversal_kind") or "") != actual_kind:
        return "rejected", "structural_receipt_kind_mismatch"

    result = answer.get("structural_result")
    records = list(result.get("records") or []) if isinstance(result, dict) else []
    if not records:
        return "rejected", "structural_result_records_missing"

    anchors = dict(receipt.get("anchor_identity") or {})
    table_ids = list(dict.fromkeys(str(value) for value in anchors.get("table_ids") or [] if str(value or "")))
    figure_ids = list(dict.fromkeys(str(value) for value in anchors.get("figure_ids") or [] if str(value or "")))
    if actual_kind == "table" and (len(table_ids) != 1 or figure_ids):
        return "rejected", "structural_table_anchor_not_unique"
    if actual_kind == "flow" and (len(figure_ids) != 1 or table_ids):
        return "rejected", "structural_flow_anchor_not_unique"

    normalized_question = _normalize_structural_anchor(question_text)
    receipt_mode = str(receipt.get("receipt_mode") or "")
    operation = str((receipt.get("predicate") or {}).get("operation") or "")
    bindings = [
        dict(record.get("structural_binding") or {})
        for record in records
        if isinstance(record.get("structural_binding"), dict)
    ]
    if len(bindings) != len(records) or any(str(item.get("source_kind") or "") != actual_kind for item in bindings):
        return "rejected", "structural_binding_metadata_missing"

    if actual_kind == "table":
        if any(str(record.get("unit_kind") or "") != "table_slot" for record in records):
            return "rejected", "structural_source_kind_mismatch"
        if receipt_mode == "lookup":
            returned_ids = [str(value) for value in receipt.get("returned_unit_ids") or []]
            if len(records) != 1 or len(returned_ids) != 1:
                return "rejected", "structural_scalar_cardinality_mismatch"
            row_label = _normalize_structural_anchor(bindings[0].get("row_label"))
            column_label = _normalize_structural_anchor(bindings[0].get("column_label"))
            if not row_label or row_label not in normalized_question:
                return "rejected", "structural_object_anchor_not_bound"
            if not column_label or column_label not in normalized_question:
                return "rejected", "structural_predicate_not_covered"
            return "terminal", "explicit_table_scalar_receipt_bound"
        if receipt_mode != "exhaustive" or not bool(receipt.get("complete")):
            return "rejected", "structural_exhaustive_scope_not_closed"
        if any(receipt.get(key) for key in ("unknown_unparsed_unit_ids", "partial_unit_ids", "missing_unit_ids")):
            return "rejected", "structural_exhaustive_scope_not_closed"
        if not _OPEN_ENUMERATION_RE.search(question_text):
            return "rejected", "structural_exhaustive_cardinality_mismatch"
        columns = list(
            dict.fromkeys(
                _normalize_structural_anchor(item.get("column_label"))
                for item in bindings
                if _normalize_structural_anchor(item.get("column_label"))
            )
        )
        if operation == "table_column_scan":
            if len(columns) != 1 or columns[0] not in normalized_question:
                return "rejected", "structural_exhaustive_predicate_mismatch"
        elif operation == "table_column_intersection":
            if (
                len(columns) < 2
                or any(column not in normalized_question for column in columns)
                or not _STRUCTURAL_INTERSECTION_RE.search(question_text)
            ):
                return "rejected", "structural_exhaustive_predicate_mismatch"
        else:
            return "rejected", "structural_exhaustive_predicate_unsupported"
        return "terminal", "explicit_table_exhaustive_receipt_bound"

    if any(str(record.get("unit_kind") or "") not in {"figure_edge", "figure_root"} for record in records):
        return "rejected", "structural_source_kind_mismatch"
    if receipt_mode == "lookup":
        if len(records) != 1 or str(records[0].get("unit_kind") or "") != "figure_root":
            return "rejected", "structural_flow_cardinality_mismatch"
        if not _FLOW_ROOT_PREDICATE_RE.search(question_text):
            return "rejected", "structural_predicate_not_covered"
        return "terminal", "explicit_flow_root_receipt_bound"
    if receipt_mode != "exhaustive" or not bool(receipt.get("complete")):
        return "rejected", "structural_exhaustive_scope_not_closed"
    if any(receipt.get(key) for key in ("unknown_unparsed_unit_ids", "partial_unit_ids", "missing_unit_ids")):
        return "rejected", "structural_exhaustive_scope_not_closed"
    flow_predicates = {
        "accepted_graph_outgoing_edges": _FLOW_NEXT_PREDICATE_RE,
        "accepted_graph_unique_path": _FLOW_PATH_PREDICATE_RE,
    }
    predicate_pattern = flow_predicates.get(operation)
    if predicate_pattern is None or not predicate_pattern.search(question_text):
        return "rejected", "structural_exhaustive_predicate_mismatch"
    return "terminal", "explicit_flow_exhaustive_receipt_bound"


def _structural_validation_reason(exc: Exception) -> str:
    code = str(exc)
    if code == "structural_result_receipt_mismatch":
        return code
    if code == "structural_result_record_coverage_mismatch":
        return code
    if code == "structural_binding_replay_mismatch":
        return code
    if code in {"structural_binding_hash_missing", "structural_binding_hash_mismatch"}:
        return "structural_binding_replay_mismatch"
    if code.startswith("structural_result_"):
        return "structural_result_invalid"
    return "structural_source_replay_failed"


def _validate_structural_answer_for_admission(
    conn: Any,
    *,
    question: str,
    answer: dict[str, Any] | None,
    document_contexts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Validate, replay and predicate-check one structural proposal."""

    if not isinstance(answer, dict):
        return {
            "status": "not_found",
            "validation_status": "not_found",
            "disposition": "not_found",
            "reason": "no_structural_answer",
            "answer": None,
        }
    if str(answer.get("answerability") or "") != "direct":
        return {
            "status": "non_direct",
            "validation_status": "not_found",
            "disposition": "non_direct",
            "reason": "structural_non_direct",
            "answer": None,
        }
    receipt = answer.get("structural_receipt")
    result = answer.get("structural_result")
    try:
        if not isinstance(receipt, dict) or not isinstance(result, dict):
            raise StructuralReceiptError("structural_result_receipt_mismatch")
        validate_structural_result(result, expected_receipt=receipt)
        canonical_records = [
            validate_structural_source(
                conn,
                source=record,
                document_contexts=document_contexts,
                return_canonical_source=True,
            )
            for record in result.get("records") or []
        ]
    except (StructuralReceiptError, TypeError, ValueError) as exc:
        reason = _structural_validation_reason(exc)
        return {
            "status": "rejected",
            "validation_status": "invalid",
            "disposition": "rejected",
            "reason": reason,
            "answer": None,
        }

    canonical_result = dict(result)
    canonical_result["records"] = canonical_records
    canonical_answer = dict(answer)
    canonical_answer["structural_result"] = canonical_result
    canonical_answer["structural_receipt"] = dict(receipt)
    canonical_answer["raw_block_matches"] = canonical_records
    disposition, reason = _structural_predicate_disposition(
        question,
        canonical_answer,
    )
    if (
        disposition == "terminal"
        and str(receipt.get("traversal_kind") or "") == "flow"
    ):
        anchor_valid, anchor_reason = _validate_flow_question_anchor(
            conn,
            question=question,
            receipt=receipt,
            canonical_records=canonical_records,
            document_contexts=document_contexts,
        )
        if not anchor_valid:
            disposition, reason = "rejected", anchor_reason
    return {
        "status": "admitted_terminal" if disposition == "terminal" else "rejected",
        "validation_status": "valid",
        "disposition": disposition,
        "reason": reason,
        "answer": canonical_answer,
    }


def _normalize_structural_anchor(value: Any) -> str:
    return _STRUCTURAL_ANCHOR_PUNCT_RE.sub(
        "", unicodedata.normalize("NFKC", str(value or "")).casefold()
    )


_PUBLIC_STRUCTURAL_ANSWER_FIELDS = (
    "contract_version",
    "answer_status",
    "answerability",
    "answer_text",
    "answer_markdown",
    "evidence_tier",
    "clarifying_question",
    "missing_information",
    "absence_proven",
    "answer_interpretation",
    "limitations",
    "safe_actions",
    "retrieval_path",
    "retrieval_mode",
    "reranker_applied",
)
_STRUCTURAL_SOURCE_IDENTITY_FIELDS = (
    "source_document_id",
    "parse_run_id",
    "document_ir_hash",
    "structure_annotation_id",
    "annotation_hash",
    "projection_id",
    "unit_kind",
    "chunk_id",
    "table_id",
    "slot_id",
    "origin_cell_id",
    "slot_map_hash",
    "figure_id",
    "graph_hash",
    "edge_id",
    "from_node_id",
    "to_node_id",
    "root_node_id",
    "structural_binding_hash",
)


def _structural_source_identity_hash(record: dict[str, Any]) -> str:
    """Hash one replayed canonical identity without including source text."""

    identity = {
        key: record.get(key)
        for key in _STRUCTURAL_SOURCE_IDENTITY_FIELDS
        if record.get(key) not in {None, ""}
    }
    raw = json.dumps(
        identity,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _public_structural_owner_identity(
    record: dict[str, Any],
    document_contexts: list[dict[str, Any]],
) -> dict[str, Any]:
    owners = [
        context
        for context in document_contexts
        if isinstance(context, dict)
        and str(context.get("source_document_id") or "")
        == str(record.get("source_document_id") or "")
        and str(context.get("parse_run_id") or "")
        == str(record.get("parse_run_id") or "")
    ]
    if len(owners) != 1:
        return {}
    owner = owners[0]
    public_identity: dict[str, Any] = {}
    document_id = str(owner.get("document_id") or "").strip()
    file_id = str(
        owner.get("file_id")
        or owner.get("source_file_id")
        or owner.get("library_file_id")
        or ""
    ).strip()
    if document_id:
        public_identity["document_id"] = document_id
    if file_id:
        public_identity["file_id"] = file_id
    return public_identity


def _project_public_structural_answer(
    *,
    validated_answer: dict[str, Any],
    document_contexts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Project an admitted structural answer onto its public allowlist.

    ``validated_answer`` is the server-side object produced only after complete
    result, receipt, source and binding replay.  Receipt/result internals never
    cross this boundary.
    """

    public = {
        key: validated_answer[key]
        for key in _PUBLIC_STRUCTURAL_ANSWER_FIELDS
        if key in validated_answer
    }
    result = validated_answer.get("structural_result")
    canonical_records = (
        list(result.get("records") or [])
        if isinstance(result, dict)
        else []
    )
    public_sources: list[dict[str, Any]] = []
    for record in canonical_records:
        if not isinstance(record, dict):
            continue
        source = {
            "source_key": str(record.get("source_key") or ""),
            "source_kind": "document_structure",
            "trust_label": "已校验结构证据",
            "page_no": record.get("page_no"),
            "source_identity_hash": _structural_source_identity_hash(record),
            "structural_binding_hash": str(
                record.get("structural_binding_hash") or ""
            ),
            **_public_structural_owner_identity(record, document_contexts),
        }
        public_sources.append(
            {
                key: value
                for key, value in source.items()
                if value not in {None, ""}
            }
        )
    # Structural adapters do not produce knowledge citations. Never copy an
    # unvalidated nested object merely because its top-level name is public.
    public["knowledge_citations"] = []
    public["raw_block_matches"] = public_sources
    if _v2_answer_byte_size(public) > V2_ANSWER_MAX_BYTES:
        # A partial exhaustive source list would misstate public coverage.
        # Drop the safe projection as one unit and preserve the formal answer.
        public["raw_block_matches"] = []
    return public


def _project_public_structural_non_direct(
    answer: dict[str, Any],
) -> dict[str, Any]:
    """Publish formal limitation fields without trusting structural records."""

    public = {
        key: answer[key]
        for key in _PUBLIC_STRUCTURAL_ANSWER_FIELDS
        if key in answer
    }
    public["knowledge_citations"] = []
    public["raw_block_matches"] = []
    return public


def _structural_public_payload_too_large() -> dict[str, Any]:
    message = "结构化答案超过公共响应大小限制，无法安全发布。"
    return {
        "contract_version": "document_structure_answer/v1",
        "answer_status": "structural_public_payload_too_large",
        "answerability": "none",
        "answer_text": message,
        "answer_markdown": message,
        "evidence_tier": "none",
        "clarifying_question": "",
        "missing_information": "structural_public_payload_too_large",
        "absence_proven": False,
        "answer_interpretation": "structural_public_payload_rejected",
        "limitations": ["structural_public_payload_too_large"],
        "safe_actions": ["narrow_question"],
        "knowledge_citations": [],
        "raw_block_matches": [],
    }


def _finalize_public_structural_answer(
    answer: dict[str, Any],
    *,
    routing_updates: dict[str, Any],
) -> dict[str, Any]:
    """Attach the final trace, then enforce the structural public byte bound."""

    finalized = _attach_routing_trace(dict(answer), **routing_updates)
    if _v2_answer_byte_size(finalized) <= V2_ANSWER_MAX_BYTES:
        return finalized

    without_sources = dict(finalized)
    without_sources["raw_block_matches"] = []
    without_sources["knowledge_citations"] = []
    if _v2_answer_byte_size(without_sources) <= V2_ANSWER_MAX_BYTES:
        return without_sources

    without_trace = dict(without_sources)
    without_trace.pop("routing_trace", None)
    if _v2_answer_byte_size(without_trace) <= V2_ANSWER_MAX_BYTES:
        return without_trace

    return _structural_public_payload_too_large()


def _structural_qa_mode() -> str:
    mode = str(getattr(get_settings(), "document_rag_structural_qa_mode", "off") or "off").strip().lower()
    return mode if mode in {"off", "shadow", "active"} else "off"


def _structural_source_identity_hashes(answer: dict[str, Any] | None) -> list[str]:
    if not isinstance(answer, dict):
        return []
    result = answer.get("structural_result")
    records = (
        result.get("records") if isinstance(result, dict) else answer.get("raw_block_matches")
    ) or []
    keys = (
        "source_document_id",
        "parse_run_id",
        "document_ir_hash",
        "structure_annotation_id",
        "annotation_hash",
        "projection_id",
        "unit_kind",
        "table_id",
        "slot_id",
        "origin_cell_id",
        "figure_id",
        "edge_id",
        "root_node_id",
        "structural_binding_hash",
    )
    hashes: list[str] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        identity = {key: record.get(key) for key in keys if record.get(key) is not None}
        raw = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        hashes.append("sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest())
    return list(dict.fromkeys(hashes))[:8]


def _attach_structural_shadow_audit(
    answer: dict[str, Any],
    *,
    proposed: dict[str, Any] | None,
    disposition: str,
    reason: str,
    validation_status: str = "valid",
    source_identity_hashes: list[str] | None = None,
) -> dict[str, Any]:
    audit = {
        "attempted": True,
        "validation_status": validation_status,
        "proposed_answerability": str((proposed or {}).get("answerability") or "none"),
        "retrieval_path": str((proposed or {}).get("retrieval_path") or ""),
        "disposition": disposition,
        "reason": reason,
        "source_identity_hashes": (
            list(source_identity_hashes)
            if source_identity_hashes is not None
            else (
                _structural_source_identity_hashes(proposed)
                if validation_status == "valid"
                else []
            )
        ),
    }
    if len(json.dumps(audit, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > STRUCTURAL_SHADOW_AUDIT_MAX_BYTES:
        return answer
    candidate = dict(answer)
    candidate["structural_shadow_audit"] = audit
    if _v2_answer_byte_size(candidate) <= V2_ANSWER_MAX_BYTES:
        return candidate
    return answer


def _structural_document_identity_hash(
    context: dict[str, Any],
    *,
    selected_index: int = 0,
    context_class: str = "",
) -> str:
    identity = {
        "selected_index": int(selected_index),
        "context_class": str(context_class or ""),
        "source_document_id": str(context.get("source_document_id") or ""),
        "parse_run_id": str(context.get("parse_run_id") or ""),
        "kb_doc_id": str(context.get("kb_doc_id") or ""),
        "version_id": str(context.get("version_id") or ""),
        "source_run_id": str(context.get("source_run_id") or context.get("run_id") or ""),
        "collection_id": str(context.get("collection_id") or ""),
    }
    raw = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _multi_structural_context_class(
    document: Any,
    *,
    seen_exact_owners: set[tuple[str, str]],
) -> str:
    if not isinstance(document, dict):
        return "invalid_or_unsupported_context"
    source_document_id = str(document.get("source_document_id") or "").strip()
    parse_run_id = str(document.get("parse_run_id") or "").strip()
    if source_document_id and parse_run_id:
        owner = (source_document_id, parse_run_id)
        if owner in seen_exact_owners:
            return "duplicate_exact_owner"
        seen_exact_owners.add(owner)
        return "exact_canonical"
    if source_document_id or parse_run_id:
        return "missing_canonical_lifecycle"
    context_type = str(document.get("context_type") or "")
    if (
        str(document.get("kb_doc_id") or "").strip()
        or str(document.get("version_id") or "").strip()
        or context_type == "distilled_document_validation"
    ):
        return "distilled_or_approved"
    if (
        str(document.get("source_run_id") or "").strip()
        or str(document.get("run_id") or "").strip()
    ):
        return "legacy_document_source"
    return "invalid_or_unsupported_context"


def _multi_structural_not_attempted_reason(context_class: str) -> str:
    return {
        "distilled_or_approved": "structural_context_distilled_not_attempted",
        "legacy_document_source": "structural_context_legacy_not_attempted",
        "missing_canonical_lifecycle": "structural_context_lifecycle_missing",
        "duplicate_exact_owner": "structural_context_duplicate_owner",
        "invalid_or_unsupported_context": "structural_context_unsupported",
    }.get(context_class, "structural_context_unsupported")


def _multi_structural_coverage_reason(entries: list[dict[str, Any]]) -> str | None:
    if any(item.get("context_class") == "duplicate_exact_owner" for item in entries):
        return "multi_document_structural_duplicate_owner"
    if any(
        item.get("context_class") == "invalid_or_unsupported_context"
        for item in entries
    ):
        return "multi_document_structural_context_unsupported"
    if any(
        item.get("context_class") != "exact_canonical"
        or not item.get("attempted")
        for item in entries
    ):
        return "multi_document_structural_coverage_incomplete"
    return None


def _multi_structural_winner_has_exact_owner(entry: dict[str, Any]) -> bool:
    answer = entry.get("answer")
    context = entry.get("_document_context")
    if not isinstance(answer, dict) or not isinstance(context, dict):
        return False
    expected_owner = (
        str(context.get("source_document_id") or ""),
        str(context.get("parse_run_id") or ""),
    )
    records = list(
        ((answer.get("structural_result") or {}).get("records") or [])
        if isinstance(answer.get("structural_result"), dict)
        else []
    )
    owners = {
        (
            str(record.get("source_document_id") or ""),
            str(record.get("parse_run_id") or ""),
        )
        for record in records
        if isinstance(record, dict)
    }
    return bool(records) and owners == {expected_owner}


def _attach_multi_structural_shadow_audit(
    answer: dict[str, Any],
    *,
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    if len(entries) > MULTI_STRUCTURAL_SHADOW_MAX_DOCUMENTS:
        return answer
    documents = [
        {
            "selected_index": int(item.get("selected_index") or 0),
            "document_identity_hash": str(item.get("document_identity_hash") or "")[:80],
            "context_class": str(item.get("context_class") or "invalid_or_unsupported_context")[:64],
            "attempted": bool(item.get("attempted")),
            "attempt_status": str(item.get("attempt_status") or "not_attempted")[:64],
            "validation_status": str(item.get("validation_status") or "not_found")[:64],
            "proposed_answerability": str(item.get("proposed_answerability") or "none")[:64],
            "retrieval_path": str(item.get("retrieval_path") or "")[:128],
            "disposition": str(item.get("disposition") or "not_found")[:64],
            "reason": str(item.get("reason") or "no_structural_answer")[:128],
            "source_identity_hashes": [
                str(value)[:80]
                for value in list(item.get("source_identity_hashes") or [])[:8]
            ],
        }
        for item in entries
    ]
    audit = {
        "mode": "shadow",
        "selected_document_count": len(entries),
        "ledger_entry_count": len(entries),
        "attempted_document_count": sum(1 for item in entries if item.get("attempted")),
        "not_attempted_document_count": sum(
            1 for item in entries if not item.get("attempted")
        ),
        "documents": documents,
    }
    if len(json.dumps(audit, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > STRUCTURAL_SHADOW_AUDIT_MAX_BYTES:
        return answer
    candidate = dict(answer)
    candidate["structural_shadow_audit"] = audit
    if _v2_answer_byte_size(candidate) <= V2_ANSWER_MAX_BYTES:
        return candidate
    return answer


def _attach_routing_trace(answer: dict[str, Any], **updates: Any) -> dict[str, Any]:
    """Attach a bounded, public-safe route explanation without source content."""

    defaults: dict[str, Any] = {
        "retrieved_candidate_count": 0,
        "visible_candidate_count": 0,
        "support_outcome": str(answer.get("answerability") or "none"),
        "support_reason_codes": [],
        "structural_disposition": "not_attempted",
        "structural_reason": None,
        "target_rescue_attempted": False,
        "target_rescue_applied": False,
        "target_rescue_added_count": 0,
        "target_rescue_skip_reason": None,
        "visual_attempted": False,
        "visual_adopted": False,
        "visual_reason": None,
        "final_route": "unknown",
    }
    existing = answer.get("routing_trace")
    if isinstance(existing, dict):
        defaults.update(
            {key: existing[key] for key in _ROUTING_TRACE_FIELDS if key in existing}
        )
    defaults.update({key: value for key, value in updates.items() if key in _ROUTING_TRACE_FIELDS})
    reasons = defaults.get("support_reason_codes")
    defaults["support_reason_codes"] = list(
        dict.fromkeys(str(value) for value in reasons or [] if str(value or ""))
    )[:8]
    trace = {key: defaults[key] for key in _ROUTING_TRACE_FIELDS}
    evidence_values: dict[str, Any] = {}
    if isinstance(existing, dict):
        evidence_values.update(
            {
                key: existing[key]
                for key in _EVIDENCE_REVIEW_ROUTING_TRACE_FIELDS
                if key in existing
            }
        )
    evidence_values.update(
        {
            key: value
            for key, value in updates.items()
            if key in _EVIDENCE_REVIEW_ROUTING_TRACE_FIELDS
        }
    )
    if evidence_values.get("prose_response_mode") == "evidence_only":
        trace.update(evidence_values)
    if len(json.dumps(trace, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > ROUTING_TRACE_MAX_BYTES:
        trace["support_reason_codes"] = ["routing_trace_truncated"]
        trace["structural_reason"] = None
        trace["visual_reason"] = None
        trace["target_rescue_skip_reason"] = None
    if str(answer.get("contract_version") or "") == V2_CONTRACT_VERSION:
        candidate = dict(answer)
        candidate["routing_trace"] = trace
        if _v2_answer_byte_size(candidate) > V2_ANSWER_MAX_BYTES:
            return answer
    answer["routing_trace"] = trace
    return answer


class DocumentViewProjectionError(Exception):
    """A validated decision could not be bound to exactly one pinned source."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def _v2_source_key(kind: str, payload: dict[str, Any]) -> str:
    """Source identity for V2 projections.

    Deliberately a separate namespace from the legacy `_source_key` payloads:
    a V2 source additionally pins its owning document, and legacy answers must
    keep byte-identical keys.
    """
    return _source_key(kind, {"identity_version": "document_view_v2", **payload})


def _v2_approved_source_key(ref: dict[str, Any]) -> str:
    return _v2_source_key(
        "approved",
        {
            "owner_document_id": str(ref.get("document_id") or ""),
            "owner_version_id": str(ref.get("version_id") or ""),
            "owner_collection_id": str(ref.get("collection_id") or ""),
            "item_id": str(ref.get("item_id") or ""),
            "source_chunk_id": str(ref.get("source_chunk_id") or ""),
            "quote_hash": str(ref.get("quote_hash") or ""),
            "page_no": ref.get("page_no"),
        },
    )


def _v2_raw_source_key(match: dict[str, Any]) -> str:
    return _v2_source_key(
        "raw",
        {
            "owner_document_id": str(match.get("document_id") or ""),
            "source_bucket": str(match.get("source_bucket") or ""),
            "doc_id": str(match.get("doc_id") or ""),
            "run_id": str(match.get("run_id") or ""),
            "file_id": str(match.get("file_id") or ""),
            "chunk_id": str(match.get("chunk_id") or ""),
            "block_id": str(match.get("block_id") or ""),
            "paragraph_id": str(match.get("paragraph_id") or ""),
            "page_no": match.get("page_no"),
            "raw_text_hash": str(match.get("raw_text_hash") or ""),
        },
    )


def _context_document_title(context: dict[str, Any]) -> str:
    return str(context.get("document_title") or context.get("source_title") or "")


def _v2_canonical_candidate_identity(
    candidate: dict[str, Any],
) -> tuple[str, str, str]:
    """Validate and return one gateway-owned canonical child identity.

    The answerability model can select only ``candidate_id`` plus an exact
    quote; it never owns source identity.  This host-side check makes sure the
    normalized candidate still carries the same child/source/scope triple that
    the v3 retrieval gateway validated before a document view can bind it.
    """

    doc_id = str(candidate.get("doc_id") or "")
    parse_run_id = str(candidate.get("parse_run_id") or "")
    projection_id = str(candidate.get("projection_id") or "")
    exact_scope = candidate.get("exact_evidence_scope")
    expected_scope = {
        "doc_id": doc_id,
        "active_parse_run_id": parse_run_id,
        "active_projection_id": projection_id,
        "retrieval_tier": "canonical",
    }
    if (
        not doc_id
        or not parse_run_id
        or not projection_id
        or str(candidate.get("retrieval_tier") or "") != "canonical"
        or not isinstance(exact_scope, dict)
        or exact_scope != expected_scope
    ):
        raise DocumentViewProjectionError("document_view_source_owner_invalid")

    child_id = str(candidate.get("chunk_id") or "")
    child_identity = candidate.get("child_identity")
    if (
        not child_id
        or not isinstance(child_identity, dict)
        or str(child_identity.get("child_id") or "") != child_id
        or child_identity.get("semantic_parent_id")
        != candidate.get("semantic_parent_id")
        or child_identity.get("child_order_in_parent")
        != candidate.get("child_order_in_parent")
    ):
        raise DocumentViewProjectionError("document_view_source_owner_invalid")

    source_identity = candidate.get("source_identity")
    source_unit_id = str(candidate.get("source_unit_id") or "")
    evidence_text_hash = str(candidate.get("evidence_text_hash") or "")
    snapshot = str(candidate.get("text") or "")
    snapshot_hash = "sha256:" + hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
    if (
        not isinstance(source_identity, dict)
        or not source_unit_id
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", evidence_text_hash)
        or snapshot_hash != evidence_text_hash
        or source_identity.get("exact_evidence_scope") != exact_scope
        or str(source_identity.get("doc_id") or "") != doc_id
        or str(source_identity.get("source_unit_id") or "") != source_unit_id
        or source_identity.get("page_no") != candidate.get("page_no")
        or source_identity.get("paragraph_id") != candidate.get("paragraph_id")
        or str(source_identity.get("evidence_text_hash") or "")
        != evidence_text_hash
    ):
        raise DocumentViewProjectionError("document_view_source_owner_invalid")
    return doc_id, parse_run_id, projection_id


def _v2_owner_context(
    candidate: dict[str, Any],
    document_contexts: list[dict[str, Any]],
) -> tuple[dict[str, Any], str]:
    """Bind one checked candidate to exactly one pinned document context."""

    bucket = str(candidate.get("source_bucket") or "")
    if not bucket:
        bucket = (
            "approved_knowledge"
            if candidate.get("evidence_tier") == "approved_knowledge"
            else "document_source"
        )
    candidate_version_id = str(candidate.get("version_id") or "")
    candidate_collection_id = str(candidate.get("collection_id") or "")
    candidate_doc_id = str(candidate.get("doc_id") or "")
    candidate_run_id = str(candidate.get("run_id") or "")

    owners: list[tuple[dict[str, Any], str]] = []
    for context in document_contexts:
        if not isinstance(context, dict):
            continue
        context_type = str(context.get("context_type") or "")
        if bucket == "approved_knowledge":
            # Approved evidence can only belong to a validated distilled
            # version; a source-only session never owns approved knowledge.
            if context_type != "distilled_document_validation":
                continue
            version_id = str(context.get("version_id") or "")
            kb_doc_id = str(context.get("kb_doc_id") or "")
            collection_id = str(context.get("collection_id") or "")
            if version_id and candidate_version_id == version_id:
                owners.append((context, "approved_projected"))
            elif kb_doc_id and candidate_doc_id == kb_doc_id:
                owners.append((context, "approved_projected"))
            elif collection_id and candidate_collection_id == collection_id:
                owners.append((context, "approved_legacy_collection"))
            continue
        if bucket == "document_source":
            source_run_id = str(context.get("source_run_id") or "")
            if source_run_id and candidate_run_id == source_run_id:
                owners.append((context, "raw_document_source"))
            continue
        if bucket == "ordinary_kb":
            (
                canonical_doc_id,
                canonical_parse_run_id,
                canonical_projection_id,
            ) = _v2_canonical_candidate_identity(candidate)
            source_document_id = str(context.get("source_document_id") or "")
            parse_run_id = str(context.get("parse_run_id") or "")
            pinned_projection_id = str(
                context.get("retrieval_projection_id") or ""
            )
            if (
                source_document_id
                and parse_run_id
                and canonical_doc_id == source_document_id
                and canonical_parse_run_id == parse_run_id
                and (
                    not pinned_projection_id
                    or canonical_projection_id == pinned_projection_id
                )
            ):
                owners.append((context, "raw_canonical_source"))
            continue
    if len(owners) != 1:
        raise DocumentViewProjectionError("document_view_source_owner_invalid")
    return owners[0]


def _v2_approved_ref_for_support(
    candidate: dict[str, Any],
    exact_quote: str,
) -> dict[str, Any]:
    """Pick the single approved ref whose immutable quote holds this support."""

    normalized_support = _normalized_source_text(exact_quote)
    if not normalized_support:
        raise DocumentViewProjectionError("document_view_approved_ref_invalid")
    equal: list[dict[str, Any]] = []
    containing: list[dict[str, Any]] = []
    for ref in candidate.get("source_refs") or []:
        if not isinstance(ref, dict):
            continue
        quote_text = str(ref.get("quote_text") or "")
        stored_hash = str(ref.get("quote_hash") or "")
        if not quote_text or not stored_hash or quote_hash(quote_text) != stored_hash:
            continue
        normalized_quote = _normalized_source_text(quote_text)
        if normalized_quote == normalized_support:
            equal.append(ref)
        elif normalized_support in normalized_quote:
            containing.append(ref)
    if len(equal) == 1:
        return equal[0]
    if not equal and len(containing) == 1:
        return containing[0]
    raise DocumentViewProjectionError("document_view_approved_ref_invalid")


def _v2_bound_source(
    candidate: dict[str, Any],
    exact_quote: str,
    context: dict[str, Any],
    owner_kind: str,
) -> tuple[str, dict[str, Any]]:
    """Build one public source entry from a validated support."""

    document_id = str(context.get("document_id") or "")
    document_title = _context_document_title(context)
    if owner_kind.startswith("approved"):
        ref = _v2_approved_ref_for_support(candidate, exact_quote)
        entry = {
            **{
                key: value
                for key, value in ref.items()
                if key not in {"source_key", "matched_excerpt"}
            },
            "document_id": document_id,
            "document_title": document_title,
            "version_id": str(context.get("version_id") or ""),
            "collection_id": str(context.get("collection_id") or ""),
            "item_id": str(candidate.get("item_id") or ref.get("owner_id") or ""),
            # The immutable ref quote/hash stay the detail identity; only this
            # field previews the validated support.
            "matched_excerpt": exact_quote,
        }
        entry["source_key"] = _v2_approved_source_key(entry)
        return "approved", entry

    snapshot = str(candidate.get("text") or "")
    if not snapshot:
        raise DocumentViewProjectionError("document_view_raw_snapshot_invalid")
    if _normalized_source_text(exact_quote) not in _normalized_source_text(snapshot):
        raise DocumentViewProjectionError("document_view_raw_excerpt_invalid")
    if owner_kind == "raw_canonical_source":
        canonical_doc_id, canonical_parse_run_id, canonical_projection_id = (
            _v2_canonical_candidate_identity(candidate)
        )
    else:
        canonical_doc_id = str(candidate.get("doc_id") or "")
        canonical_parse_run_id = str(candidate.get("run_id") or "")
        canonical_projection_id = str(candidate.get("projection_id") or "")
    entry = {
        "document_id": document_id,
        "document_title": document_title,
        "source_bucket": str(candidate.get("source_bucket") or ""),
        "doc_id": canonical_doc_id,
        "doc_title": str(candidate.get("doc_title") or document_title),
        # Canonical source loading historically calls this public field
        # ``run_id``; for v3 candidates it is exactly the gateway's active
        # parse identity, never the absent legacy hit.run_id alias.
        "run_id": canonical_parse_run_id,
        "parse_run_id": canonical_parse_run_id,
        "projection_id": canonical_projection_id,
        "file_id": str(candidate.get("file_id") or ""),
        "chunk_id": str(candidate.get("chunk_id") or ""),
        "source_unit_id": str(candidate.get("source_unit_id") or ""),
        "evidence_text_hash": str(candidate.get("evidence_text_hash") or ""),
        "block_id": "",
        "paragraph_id": str(candidate.get("paragraph_id") or ""),
        "page_no": candidate.get("page_no"),
        "locator": str(candidate.get("paragraph_id") or ""),
        "source_role": "source_document",
        "source_type": candidate.get("source_type"),
        "locator_quality": "selected_by_answerability",
        # The complete bounded snapshot is what the hash covers; it is never
        # replaced by the support substring.
        "quote_text": snapshot,
        "raw_text_hash": _raw_text_hash(snapshot),
        "matched_excerpt": exact_quote,
    }
    block_match = re.match(r"block:([^:]+):window:\d+$", entry["paragraph_id"])
    if block_match:
        entry["block_id"] = block_match.group(1)
    entry["source_key"] = _v2_raw_source_key(entry)
    return "raw", entry


def _v2_answer_text(claims: list[str]) -> str:
    if len(claims) == 1:
        return claims[0]
    return "\n".join(f"{index}. {text}" for index, text in enumerate(claims, start=1))


def _v2_evidence_tier(tiers: set[str]) -> str:
    if not tiers:
        return "none"
    if len(tiers) > 1:
        return "mixed"
    return next(iter(tiers))


def _v2_projection_failure(
    result: dict[str, Any],
    *,
    kind: str,
    multi_document: bool,
) -> dict[str, Any]:
    del multi_document
    audit = dict(result.get("audit") or {})
    audit["validation_status"] = "contract_invalid"
    audit["validation_error_kind"] = kind
    return _v2_public_answer(
        {
            **result,
            "audit": audit,
            "answerability": "none",
            "answer_status": "evidence_validation_failed",
            "answer_text": V2_VALIDATION_FAILURE_TEXT,
            "answer_markdown": V2_VALIDATION_FAILURE_TEXT,
            "evidence_tier": "none",
            "clarifying_question": "",
            "missing_information": "",
            "knowledge_citations": [],
            "raw_block_matches": [],
            "document_groups": [],
        },
        allow_truncation=False,
    )


def _v2_answer_byte_size(answer: dict[str, Any]) -> int:
    return len(
        json.dumps(
            answer, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    )


def _v2_public_answer(
    answer: dict[str, Any],
    *,
    allow_truncation: bool = True,
) -> dict[str, Any]:
    """Reduce the projection to the public/audit whitelist and bound its size."""

    public = {
        key: answer[key] for key in V2_PUBLIC_ANSWER_FIELDS if key in answer
    }
    public.setdefault("absence_proven", False)
    public.setdefault("answer_interpretation", "selected_evidence_only")
    public.setdefault("limitations", ["document_scope_only"])
    public.setdefault("safe_actions", ["clarify_question", "report_possible_omission"])
    if _v2_answer_byte_size(public) <= V2_ANSWER_MAX_BYTES:
        return public
    if not allow_truncation:
        # The failure envelope carries no evidence, so only the audit/telemetry
        # fields can still be oversize. Drop them rather than losing the
        # distinct fail-closed status.
        for key in (
            "retrieval_meta",
            "timings_ms",
            "checked_candidate_ids",
            "fast_checked_candidate_ids",
            "deep_checked_candidate_ids",
        ):
            public.pop(key, None)
            if _v2_answer_byte_size(public) <= V2_ANSWER_MAX_BYTES:
                return public
        public["audit"] = {
            "validation_status": "contract_invalid",
            "validation_error_kind": "document_view_payload_too_large",
        }
        return public
    return _v2_projection_failure(
        answer,
        kind="document_view_payload_too_large",
        multi_document=False,
    )


def project_v2_document_answer(
    result: dict[str, Any],
    *,
    document_contexts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Project a validated V2 decision onto the document answer view."""

    multi_document = len(document_contexts) > 1
    decision_status = str(result.get("decision_status") or "")
    candidate_by_id: dict[str, dict[str, Any]] = {}
    candidate_identity_conflict = False
    for candidate in result.get("candidate_records") or []:
        if not isinstance(candidate, dict):
            continue
        candidate_id = str(candidate.get("candidate_id") or "")
        if not candidate_id:
            continue
        existing = candidate_by_id.get(candidate_id)
        if existing is not None and existing != candidate:
            candidate_identity_conflict = True
            break
        candidate_by_id.setdefault(candidate_id, candidate)
    try:
        if candidate_identity_conflict:
            raise DocumentViewProjectionError("document_view_candidate_ambiguous")
        selected_candidates: list[dict[str, Any]] = []
        selected_candidate_ids: set[str] = set()
        if decision_status == "ok":
            for claim in result.get("resolved_claims") or []:
                if not isinstance(claim, dict):
                    raise DocumentViewProjectionError("document_view_claim_invalid")
                for support in claim.get("supports") or []:
                    if not isinstance(support, dict):
                        raise DocumentViewProjectionError("document_view_claim_invalid")
                    candidate_id = str(support.get("candidate_id") or "")
                    candidate = candidate_by_id.get(candidate_id)
                    if candidate is None:
                        raise DocumentViewProjectionError(
                            "document_view_candidate_unknown"
                        )
                    if candidate_id not in selected_candidate_ids:
                        selected_candidate_ids.add(candidate_id)
                        selected_candidates.append(candidate)
        resolve_authoritative_retrieval_provenance(
            result.get("retrieval_meta")
            if isinstance(result.get("retrieval_meta"), dict)
            else None,
            selected_candidates=selected_candidates,
        )
    except RetrievalProvenanceError:
        return _v2_projection_failure(
            result,
            kind="document_retrieval_provenance_invalid",
            multi_document=multi_document,
        )
    except DocumentViewProjectionError as exc:
        return _v2_projection_failure(
            result,
            kind=exc.kind,
            multi_document=multi_document,
        )
    if decision_status != "ok":
        return _v2_public_answer(
            {
                **result,
                "answer_status": "evidence_validation_failed",
                "answer_text": V2_VALIDATION_FAILURE_TEXT,
                "answer_markdown": V2_VALIDATION_FAILURE_TEXT,
                "evidence_tier": "none",
                "clarifying_question": "",
                "missing_information": "",
                "knowledge_citations": [],
                "raw_block_matches": [],
                "document_groups": [],
            },
            allow_truncation=False,
        )

    answerability = str(result.get("answerability") or "none")
    try:
        claim_texts: list[str] = []
        citations: list[dict[str, Any]] = []
        raw_matches: list[dict[str, Any]] = []
        groups_by_owner: dict[str, dict[str, Any]] = {}
        seen_source_keys: set[str] = set()
        tiers: set[str] = set()
        for claim in result.get("resolved_claims") or []:
            if not isinstance(claim, dict):
                raise DocumentViewProjectionError("document_view_claim_invalid")
            claim_text = str(claim.get("text") or "").strip()
            if not claim_text:
                raise DocumentViewProjectionError("document_view_claim_invalid")
            claim_texts.append(claim_text)
            for support in claim.get("supports") or []:
                if not isinstance(support, dict):
                    raise DocumentViewProjectionError("document_view_claim_invalid")
                candidate = candidate_by_id.get(str(support.get("candidate_id") or ""))
                if candidate is None:
                    raise DocumentViewProjectionError("document_view_candidate_unknown")
                context, owner_kind = _v2_owner_context(candidate, document_contexts)
                kind, entry = _v2_bound_source(
                    candidate,
                    str(support.get("exact_quote") or ""),
                    context,
                    owner_kind,
                )
                tiers.add(
                    "approved_knowledge" if kind == "approved" else "source_document"
                )
                source_key = str(entry["source_key"])
                if source_key in seen_source_keys:
                    continue
                seen_source_keys.add(source_key)
                if kind == "approved":
                    citation = {
                        "item_id": entry.get("item_id") or entry.get("source_chunk_id"),
                        "claim_text": claim_text,
                        "review_status": "approved",
                        "source_refs": [entry],
                    }
                    citations.append(citation)
                    owner_id = str(context.get("document_id") or "")
                    group = groups_by_owner.setdefault(
                        owner_id,
                        {
                            "document_id": owner_id,
                            "document_title": _context_document_title(context),
                            "version_id": context.get("version_id"),
                            "version_number": context.get("version_number"),
                            "knowledge_citations": [],
                        },
                    )
                    group["knowledge_citations"].append(citation)
                else:
                    raw_matches.append(entry)
    except DocumentViewProjectionError as exc:
        return _v2_projection_failure(
            result,
            kind=exc.kind,
            multi_document=multi_document,
        )

    unresolved_texts = [
        str(claim.get("text") or "").strip()
        for claim in result.get("unresolved_claims") or []
        if isinstance(claim, dict) and str(claim.get("text") or "").strip()
    ]
    clarifying_question = str(result.get("clarifying_question") or "").strip()
    evidence_tier = _v2_evidence_tier(tiers)
    answer_text = _v2_answer_text(claim_texts)
    missing_information = ""

    if answerability in {"direct", "partial"}:
        if not answer_text:
            return _v2_projection_failure(
                result,
                kind="document_view_empty_answer_text",
                multi_document=multi_document,
            )
        if answerability == "direct":
            answer_status = (
                "possible_distillation_gap"
                if evidence_tier == "source_document"
                else "answered"
            )
            answer_markdown = answer_text
        else:
            answer_status = "partial"
            missing_information = "；".join(unresolved_texts)
            answer_markdown = answer_text + (
                f"\n\n尚不能确定：{missing_information}" if missing_information else ""
            )
    elif answerability == "needs_clarification":
        answer_status = "needs_clarification"
        answer_text = ""
        answer_markdown = (
            clarifying_question or "这个问题还需要明确具体药物或人群后才能可靠回答。"
        )
        citations, raw_matches, groups_by_owner = [], [], {}
        evidence_tier = "none"
    elif answerability == "conflict":
        answer_status = "evidence_conflict"
        answer_text = ""
        answer_markdown = (
            "检索到的直接证据存在冲突，当前不能合并为一个可靠结论，请先核对原文和适用条件。"
        )
        citations, raw_matches, groups_by_owner = [], [], {}
        evidence_tier = "none"
    else:
        answer_status = (
            "not_found_in_selected_documents"
            if multi_document
            else "not_found_in_document"
        )
        answer_text = ""
        target = "当前所选文档" if multi_document else "当前文档"
        answer_markdown = (
            f"{target}未检索到足够依据。这不代表文档一定没有相关内容；"
            "可以换一种问法，或明确具体药物和人群。"
        )
        citations, raw_matches, groups_by_owner = [], [], {}
        evidence_tier = "none"

    projected = {
        **result,
        "answer_status": answer_status,
        "answer_text": answer_text,
        "answer_markdown": answer_markdown,
        "evidence_tier": evidence_tier,
        "clarifying_question": clarifying_question,
        "missing_information": missing_information,
        "knowledge_citations": citations,
        "raw_block_matches": raw_matches,
        "absence_proven": False,
        "answer_interpretation": "selected_evidence_only",
        "limitations": ["document_scope_only"],
        "safe_actions": ["clarify_question", "report_possible_omission"],
    }
    if multi_document:
        projected["document_groups"] = list(groups_by_owner.values())
    return _v2_public_answer(projected)


def _format_dual_layer_answer(
    result: dict[str, Any],
    *,
    selected_document_count: int | None = None,
    document_contexts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if str(result.get("contract_version") or "") == V2_CONTRACT_VERSION:
        projected = project_v2_document_answer(
            result,
            document_contexts=list(document_contexts or []),
        )
    else:
        projected = _format_legacy_dual_layer_answer(
            result,
            selected_document_count=selected_document_count,
        )
    projected.setdefault("answer_origin", "document_evidence")
    return projected


def _attach_related_evidence_preview_to_public_answer(
    answer: dict[str, Any],
    *,
    final_route: str,
    runtime_context: dict[str, Any] | None,
) -> dict[str, Any]:
    """Attach a discardable Preview overlay after formal answer projection."""

    settings = get_settings()
    if (
        not settings.document_rag_related_evidence_preview_enabled
        or runtime_context is None
        or runtime_context.get("skip_preview") is True
    ):
        return answer

    context = runtime_context
    related_evidence, preview_audit = build_related_evidence_preview(
        enabled=True,
        final_route=final_route,
        answerability=str(answer.get("answerability") or ""),
        answer_status=str(answer.get("answer_status") or ""),
        answer_text=str(answer.get("answer_text") or ""),
        resolved_claim_count=int(context.get("resolved_claim_count") or 0),
        winning_candidates=context.get("winning_candidates") or [],
        max_items=settings.document_rag_related_evidence_preview_max_items,
        max_chars=settings.document_rag_related_evidence_preview_max_chars,
    )
    retrieval_meta = (
        dict(answer.get("retrieval_meta") or {})
        if isinstance(answer.get("retrieval_meta"), dict)
        else {}
    )
    retrieval_meta["related_evidence_preview"] = preview_audit
    tentative_answer = {
        **answer,
        "related_evidence": related_evidence,
        "retrieval_meta": retrieval_meta,
    }
    if (
        str(answer.get("contract_version") or "") == V2_CONTRACT_VERSION
        and _v2_answer_byte_size(tentative_answer) > V2_ANSWER_MAX_BYTES
    ):
        return answer
    return tentative_answer


def _project_evidence_review_preview(answer: dict[str, Any]) -> dict[str, Any]:
    """Keep validated Preview text while removing lifecycle-only identities."""

    related = answer.get("related_evidence")
    if not isinstance(related, dict):
        return answer
    items: list[dict[str, Any]] = []
    for raw_item in related.get("items") or []:
        if not isinstance(raw_item, dict):
            continue
        raw_identity = (
            raw_item.get("source_identity")
            if isinstance(raw_item.get("source_identity"), dict)
            else {}
        )
        source_identity = {
            key: raw_identity.get(key)
            for key in ("doc_id", "file_id", "page_no")
            if raw_identity.get(key) not in (None, "")
        }
        item = {
            "candidate_id": raw_item.get("candidate_id"),
            "exact_excerpt": raw_item.get("exact_excerpt"),
            "excerpt_truncated": bool(raw_item.get("excerpt_truncated")),
            "doc_id": raw_item.get("doc_id"),
            "doc_title": raw_item.get("doc_title"),
            "page_no": raw_item.get("page_no"),
            "source_type": "prose",
            "source_identity": source_identity,
            "evidence_text_hash": raw_item.get("evidence_text_hash"),
        }
        items.append(item)
    projected = dict(answer)
    projected["related_evidence"] = {
        "status": related.get("status") if items else "none",
        "message": EVIDENCE_REVIEW_MESSAGE,
        "items": items,
    }
    return projected


def _drop_related_evidence_overlay(answer: dict[str, Any]) -> dict[str, Any]:
    without_preview = dict(answer)
    without_preview.pop("related_evidence", None)
    retrieval_meta = (
        dict(without_preview.get("retrieval_meta") or {})
        if isinstance(without_preview.get("retrieval_meta"), dict)
        else None
    )
    if retrieval_meta is not None:
        retrieval_meta.pop("related_evidence_preview", None)
        without_preview["retrieval_meta"] = retrieval_meta
    return without_preview


def _finalize_evidence_review_answer(
    answer: dict[str, Any],
    *,
    routing_updates: dict[str, Any],
) -> dict[str, Any]:
    """Attach the final evidence-review trace and enforce the 128 KiB bound."""

    projected = _project_evidence_review_preview(dict(answer))
    preview = projected.get("related_evidence")
    preview_status = (
        str(preview.get("status") or "none")
        if isinstance(preview, dict)
        else "none"
    )
    finalized = _attach_routing_trace(
        projected,
        **routing_updates,
        prose_response_mode="evidence_only",
        answerability_model_attempted=False,
        answerability_call_count=0,
        structured_retry_count=0,
        preview_status=preview_status,
    )
    if _v2_answer_byte_size(finalized) <= V2_ANSWER_MAX_BYTES:
        return finalized

    without_trace = dict(finalized)
    without_trace.pop("routing_trace", None)
    if _v2_answer_byte_size(without_trace) <= V2_ANSWER_MAX_BYTES:
        return without_trace

    without_preview = _drop_related_evidence_overlay(without_trace)
    if _v2_answer_byte_size(without_preview) <= V2_ANSWER_MAX_BYTES:
        return without_preview

    # The formal evidence-review state is intentionally tiny. If an upstream
    # diagnostic overlay is unexpectedly unbounded, publish the same state
    # without optional retrieval diagnostics rather than changing its meaning.
    minimal = {
        key: without_preview[key]
        for key in (
            "contract_version",
            "decision_status",
            "answer_status",
            "answerability",
            "answer_text",
            "answer_markdown",
            "answer_origin",
            "evidence_tier",
            "clarifying_question",
            "missing_information",
            "absence_proven",
            "answer_interpretation",
            "limitations",
            "safe_actions",
            "retrieval_mode",
            "reranker_applied",
        )
        if key in without_preview
    }
    minimal["knowledge_citations"] = []
    minimal["raw_block_matches"] = []
    return minimal


def _attach_answerability_runtime_telemetry_to_public_answer(
    answer: dict[str, Any],
    *,
    runtime_context: dict[str, Any] | None,
) -> dict[str, Any]:
    """Attach discardable Phase 1 telemetry after all formal projections."""

    if (runtime_context is None or runtime_context.get('mode') is None
            or runtime_context.get('mode') == 'legacy' and not runtime_context.get('limit_hits')):
        return answer
    retrieval_meta = (
        dict(answer.get("retrieval_meta") or {})
        if isinstance(answer.get("retrieval_meta"), dict)
        else {}
    )
    public_fields = {
        "mode",
        "profile_status",
        "fallback_reason",
        "transport",
        "profile_version",
        "schema_success",
        "host_validation_success",
        "host_validation_rejection_codes",
        "failure_kind",
        "call_count",
        "retry_count",
        "elapsed_ms",
        "retry_elapsed_ms",
        "embedding_elapsed_ms",
        "retrieval_elapsed_ms",
        "total_pipeline_elapsed_ms",
        "snapshot_hash",
        "candidate_snapshot_hash",
        "requested_model",
        "attempts",
        "limit_hits",
    }
    retrieval_meta["answerability_runtime"] = {
        key: value
        for key, value in runtime_context.items()
        if key in public_fields
    }
    tentative_answer = {**answer, "retrieval_meta": retrieval_meta}
    if runtime_context.get('limit_hits'):
        from app.services.runtime_limit_visibility import safe_build_visibility as build_visibility
        tentative_answer['runtime_limits'] = build_visibility(status='success', error_target=tentative_answer,
            trace=dict(limit_hits=runtime_context['limit_hits']))
    if (
        str(answer.get("contract_version") or "") == V2_CONTRACT_VERSION
        and _v2_answer_byte_size(tentative_answer) > V2_ANSWER_MAX_BYTES
    ):
        return answer
    return tentative_answer


def _format_legacy_dual_layer_answer(
    result: dict[str, Any],
    *,
    selected_document_count: int | None = None,
) -> dict[str, Any]:
    try:
        resolve_authoritative_retrieval_provenance(
            result.get("retrieval_meta")
            if isinstance(result.get("retrieval_meta"), dict)
            else None,
            selected_candidates=(
                list(result.get("selected_candidates") or [])
                if isinstance(result.get("selected_candidates"), list)
                else []
            ),
        )
    except RetrievalProvenanceError:
        audit = dict(result.get("audit") or {})
        audit["validation_status"] = "contract_invalid"
        audit["validation_error_kind"] = "document_retrieval_provenance_invalid"
        result = {
            **result,
            "audit": audit,
            "decision_status": "contract_invalid",
            "answerability": "none",
            "answer_text": "",
            "selected_candidates": [],
        }
    citations: list[dict[str, Any]] = []
    raw_matches: list[dict[str, Any]] = []
    for candidate in result.get("selected_candidates") or []:
        if candidate.get("evidence_tier") == "approved_knowledge":
            source_refs = [
                _approved_source_ref(candidate.get("item_id"), ref)
                for ref in candidate.get("source_refs") or []
                if isinstance(ref, dict)
            ]
            claim_text = str(candidate.get("text") or "").split("\n", 1)[0].strip()
            citations.append(
                {
                    "item_id": candidate.get("item_id") or candidate.get("candidate_id"),
                    "claim_text": claim_text,
                    "review_status": "approved",
                    "source_refs": source_refs,
                }
            )
            continue
        paragraph_id = str(candidate.get("paragraph_id") or "")
        block_match = re.match(r"block:([^:]+):window:\d+$", paragraph_id)
        text = str(candidate.get("text") or "")
        raw_matches.append(
            _raw_source_match(
                {
                    "run_id": candidate.get("run_id"),
                    "file_id": candidate.get("file_id"),
                    "doc_title": candidate.get("doc_title"),
                    "block_id": block_match.group(1) if block_match else "",
                    "paragraph_id": paragraph_id,
                    "source_role": "source_document",
                    "page_no": candidate.get("page_no"),
                    "locator": paragraph_id,
                    "raw_text_hash": _raw_text_hash(text),
                    "quote_text": text,
                    "matched_excerpt": text,
                    "locator_quality": "selected_by_answerability",
                    "source_type": candidate.get("source_type"),
                }
            )
        )

    answerability = str(result.get("answerability") or "none")
    answer_text = str(result.get("answer_text") or "").strip()
    clarification = str(result.get("clarifying_question") or "").strip()
    missing = str(result.get("missing_information") or "").strip()
    decision_status = str(result.get("decision_status") or "").strip()
    requested_answer_status = str(
        result.get("answer_status") or "not_found_in_document"
    )
    evidence_validation_failed = decision_status in {
        "schema_invalid",
        "model_error",
        "retrieval_error",
        "contract_invalid",
    }
    multi_document = selected_document_count is not None
    evidence_review_required = bool(
        requested_answer_status == "evidence_review_required"
        and not evidence_validation_failed
    )
    if evidence_review_required:
        answer_markdown = ""
    elif decision_status == "model_error":
        answer_markdown = (
            "文档回答模型当前不可用，系统未能判断检索候选是否足以回答问题。"
            "这不代表文档没有相关依据，请稍后重试。"
        )
    elif decision_status == "retrieval_error":
        answer_markdown = (
            "文档检索当前不完整，系统无法可靠判断是否存在相关依据。"
            "这不代表文档没有相关内容，请稍后重试。"
        )
    elif evidence_validation_failed:
        answer_markdown = (
            "已检索到候选内容，但证据引用校验未通过。"
            "本次未生成可引用答案，请重试。"
        )
    elif answerability == "partial":
        answer_markdown = answer_text + (f"\n\n尚不能确定：{missing}" if missing else "")
    elif answerability == "needs_clarification":
        answer_markdown = clarification or "这个问题还需要明确具体药物或人群后才能可靠回答。"
    elif answerability == "conflict":
        answer_markdown = "检索到的直接证据存在冲突，当前不能合并为一个可靠结论，请先核对原文和适用条件。"
    elif answerability == "direct":
        answer_markdown = answer_text
    else:
        target = "当前所选文档" if multi_document else "当前文档"
        answer_markdown = f"{target}未检索到足够依据。这不代表文档一定没有相关内容；可以换一种问法，或明确具体药物和人群。"
    answer_status = requested_answer_status
    if decision_status == "model_error":
        answer_status = "generation_error"
    elif decision_status == "retrieval_error":
        answer_status = "retrieval_error"
    elif evidence_validation_failed:
        answer_status = "evidence_validation_failed"
    elif multi_document and answer_status == "not_found_in_document":
        answer_status = "not_found_in_selected_documents"
    return {
        **result,
        "answer_status": answer_status,
        "answer_markdown": answer_markdown,
        "knowledge_citations": citations,
        "raw_block_matches": raw_matches,
        "absence_proven": False,
        "answer_interpretation": (
            "related_evidence_only"
            if evidence_review_required
            else "selected_evidence_only"
        ),
        "limitations": (
            ["generative_answer_disabled", "evidence_requires_user_review"]
            if evidence_review_required
            else ["document_scope_only"]
        ),
        "safe_actions": (
            [
                "review_related_evidence",
                "open_source_document",
                "refine_question",
            ]
            if evidence_review_required
            else ["clarify_question", "report_possible_omission"]
        ),
    }


def resolve_canonical_source_scope(
    conn: Any, source_run_ids: list[str]
) -> tuple[list[str], list[str]]:
    """Split legacy `document_source` runs from canonical KB documents (D10).

    A document that has been rebuilt answers from the canonical KB projection,
    filtered to its *active* parse run — there is no second source index for it.
    A document that has not been rebuilt yet keeps using its `document_source`
    run for the compatibility window, so no question loses its source layer
    mid-migration.

    Returns ``(canonical_doc_ids, remaining_source_run_ids)``.
    """
    clean = [str(item).strip() for item in source_run_ids if str(item or "").strip()]
    clean = list(dict.fromkeys(clean))
    if not clean:
        return [], []
    rows = fetch_all(
        conn,
        """SELECT p.distillation_run_id, p.parse_run_id, p.source_document_id,
                  d.active_parse_run_id
             FROM document_parse_runs p
             JOIN kb_documents d ON d.doc_id = p.source_document_id
            WHERE p.distillation_run_id = ANY(%s)
              AND p.source_document_id IS NOT NULL""",
        (clean,),
    )
    canonical_doc_ids: list[str] = []
    converged_runs: set[str] = set()
    for row in rows:
        active = str(row.get("active_parse_run_id") or "").strip()
        # Only the *active* run counts. A superseded or still-staged parse run
        # must not be served, and must not silently take the source layer away
        # from the legacy run that is still answering.
        if not active or active != str(row.get("parse_run_id") or "").strip():
            continue
        doc_id = str(row.get("source_document_id") or "").strip()
        if doc_id:
            canonical_doc_ids.append(doc_id)
            converged_runs.add(str(row.get("distillation_run_id") or "").strip())
    return (
        list(dict.fromkeys(canonical_doc_ids)),
        [run_id for run_id in clean if run_id not in converged_runs],
    )


def _require_direct_document_access(
    conn: Any,
    *,
    authorization_context: Any,
    requested_doc_ids: list[str],
    requested_source_run_ids: list[str],
    pinned_doc_pairs: list[tuple[str, str]],
) -> None:
    """Re-resolve ACL and active identity before any direct source reader.

    Prose retrieval already crosses the gateway. Structural and visual routes
    can return source evidence before prose retrieval begins, so they must
    establish the same authenticated, readable scope first. Caller context is
    never accepted as an authorization grant.
    """
    from app.services.document_retrieval_gateway import (
        RequestedScope,
        resolve_retrieval_scope,
    )

    exact_doc_ids = list(
        dict.fromkeys(
            str(value or "").strip()
            for value in requested_doc_ids
            if str(value or "").strip()
        )
    )
    exact_run_ids = list(
        dict.fromkeys(
            str(value or "").strip()
            for value in requested_source_run_ids
            if str(value or "").strip()
        )
    )
    resolved = resolve_retrieval_scope(
        conn,
        authorization_context,
        RequestedScope(
            requested_doc_ids=tuple(exact_doc_ids),
            document_source_run_ids=tuple(exact_run_ids),
        ),
    )
    canonical_by_doc = {
        item.doc_id: (item.active_parse_run_id, item.active_projection_id)
        for item in resolved.canonical_scopes
    }
    readable_doc_ids = set(canonical_by_doc)
    readable_doc_ids.update(item.doc_id for item in resolved.approved_derived_scopes)
    readable_doc_ids.update(item.doc_id for item in resolved.seed_scopes)
    if set(exact_doc_ids) - readable_doc_ids:
        raise ValueError("document_retrieval_authorization_required")
    for doc_id, parse_run_id in pinned_doc_pairs:
        active_identity = canonical_by_doc.get(str(doc_id or "").strip())
        if (
            active_identity is None
            or active_identity[0] != str(parse_run_id or "").strip()
            or not active_identity[1]
        ):
            raise ValueError("document_retrieval_authorization_required")
    readable_run_ids = {item.run_id for item in resolved.document_source_scopes}
    if set(exact_run_ids) - readable_run_ids:
        raise ValueError("document_retrieval_authorization_required")


def build_document_grounded_answer(
    conn: Any,
    context: dict[str, Any],
    question: str,
    run_dir: Path | None = None,
    *,
    actor_user_id: str = "",
    session_id: str = "",
) -> dict[str, Any]:
    del run_dir
    actor = str(actor_user_id or "").strip()
    session_key = str(session_id or "").strip()
    session_row = fetch_one(
        conn,
        "SELECT user_id FROM chat_sessions WHERE session_id=%s",
        (session_key,),
    ) if session_key else None
    if not actor or not session_row or str(session_row.get("user_id") or "") != actor:
        raise ValueError("document_retrieval_authorization_required")
    from app.services.document_retrieval_gateway import AuthorizationContext

    authorization_context = AuthorizationContext(
        kind="user_chat",
        actor_user_id=actor,
        session_id=session_key,
    )

    source_run_id = str(context.get("source_run_id") or "").strip()
    source_document_id = str(context.get("source_document_id") or "").strip()
    pinned_parse_run_id = str(context.get("parse_run_id") or "").strip()
    if source_document_id and pinned_parse_run_id:
        canonical_doc_ids = [source_document_id]
        canonical_doc_pairs = [(source_document_id, pinned_parse_run_id)]
        source_run_ids: list[str] = []
    else:
        canonical_doc_ids, source_run_ids = resolve_canonical_source_scope(
            conn, [source_run_id] if source_run_id else []
        )
        canonical_doc_pairs = []
    direct_doc_ids = list(canonical_doc_ids)
    kb_doc_id = str(context.get("kb_doc_id") or "").strip()
    if kb_doc_id:
        direct_doc_ids.append(kb_doc_id)
    direct_access_checked = False

    def require_direct_access() -> None:
        nonlocal direct_access_checked
        if direct_access_checked:
            return
        _require_direct_document_access(
            conn,
            authorization_context=authorization_context,
            requested_doc_ids=direct_doc_ids,
            requested_source_run_ids=source_run_ids,
            pinned_doc_pairs=canonical_doc_pairs,
        )
        direct_access_checked = True

    # Flow diagrams are answered by re-reading original PDF pixels (prefer the
    # figure region, otherwise the full page). Parsed nodes/edges only locate
    # the asset and are never sent to the vision model, so they cannot anchor it.
    flow_visual_attempted = is_flow_visual_question(question)
    # The resolver is attempted before prose RAG, and a prose miss may later
    # fall back to an original-page visual. Freeze direct-source authorization
    # once up front so neither path becomes an ACL exception merely because the
    # question classifier returned ``None``.
    require_direct_access()
    from app.services.document_source_quote_publication_service import (
        build_controlled_excerpt_answer,
        controlled_excerpt_binding_present,
    )

    if controlled_excerpt_binding_present(context):
        controlled_scope = {
            "ordinary_kb_doc_ids": canonical_doc_ids,
            "ordinary_kb_doc_pairs": canonical_doc_pairs,
            "distilled_kb_doc_ids": [],
            "document_source_run_ids": source_run_ids,
            "exclude_raw_structural_candidates": True,
        }
        return build_controlled_excerpt_answer(
            conn,
            context=context,
            question=question,
            scope=controlled_scope,
            collection_id="",
            authorization_context=authorization_context,
        )
    if flow_visual_attempted:
        visual_answer = resolve_visual_page_question(
            conn,
            context,
            question,
            kind="flow",
        )
        if visual_answer is not None:
            return _attach_routing_trace(
                visual_answer,
                visual_attempted=True,
                visual_adopted=True,
                visual_reason="explicit_flow_question",
                final_route="flow_visual",
            )

    structural_mode = _structural_qa_mode()
    structural_answer: dict[str, Any] | None = None
    structural_disposition = "disabled" if structural_mode == "off" else "not_found"
    structural_reason = (
        "structural_qa_disabled" if structural_mode == "off" else "no_structural_answer"
    )
    shadow_disposition = structural_disposition
    structural_validation_status = "not_found"
    validated_structural_answer: dict[str, Any] | None = None
    if structural_mode != "off":
        structural_answer = resolve_structural_question(conn, context, question)
        if structural_answer is not None:
            structural_path = str(structural_answer.get("retrieval_path") or "")
            if str(structural_answer.get("answerability") or "") == "direct":
                admission = _validate_structural_answer_for_admission(
                    conn,
                    question=question,
                    answer=structural_answer,
                    document_contexts=[context],
                )
                proposed_disposition = str(admission["disposition"])
                proposed_reason = str(admission["reason"])
                structural_validation_status = str(admission["validation_status"])
                validated_structural_answer = admission.get("answer")
            else:
                proposed_disposition, proposed_reason = (
                    "terminal",
                    "structural_non_direct",
                )
                structural_validation_status = "not_found"
            if structural_mode == "shadow":
                shadow_disposition = proposed_disposition
                structural_disposition = "shadow"
                structural_reason = proposed_reason
            elif str(structural_answer.get("answerability") or "") == "direct":
                structural_disposition = proposed_disposition
                structural_reason = proposed_reason
                if structural_disposition == "terminal" and validated_structural_answer is not None:
                    return _finalize_public_structural_answer(
                        _project_public_structural_answer(
                            validated_answer=validated_structural_answer,
                            document_contexts=[context],
                        ),
                        routing_updates={
                            "structural_disposition": structural_disposition,
                            "structural_reason": structural_reason,
                            "visual_attempted": bool(
                                structural_path.startswith("flow_")
                            ),
                            "visual_adopted": False,
                            "visual_reason": (
                                "flow_visual_unavailable"
                                if structural_path.startswith("flow_")
                                else None
                            ),
                            "final_route": "structural",
                        },
                    )
                # A direct proposal that fails the explicit binding guard is
                # discarded wholesale. It cannot later become a partial answer
                # or a citation merely because prose also returns no support.
            else:
                structural_disposition = proposed_disposition
                structural_reason = proposed_reason
                fallback_kind = "table" if structural_path.startswith("table_") else ""
                if fallback_kind:
                    visual_answer = resolve_visual_page_question(
                        conn,
                        context,
                        question,
                        kind=fallback_kind,
                    )
                    if visual_answer is not None:
                        return _attach_routing_trace(
                            visual_answer,
                            structural_disposition="terminal",
                            structural_reason="non_direct_table_structure",
                            visual_attempted=True,
                            visual_adopted=True,
                            visual_reason="validated_table_structure",
                            final_route="table_visual",
                        )
                return _attach_routing_trace(
                    _project_public_structural_non_direct(structural_answer),
                    structural_disposition="terminal",
                    structural_reason="structural_non_direct",
                    visual_attempted=bool(fallback_kind),
                    visual_adopted=False,
                    visual_reason="table_visual_unavailable" if fallback_kind else None,
                    final_route="structural",
                )
    scope = {
        "ordinary_kb_doc_ids": canonical_doc_ids,
        "ordinary_kb_doc_pairs": canonical_doc_pairs,
        "distilled_kb_doc_ids": [str(context.get("kb_doc_id") or "")] if context.get("kb_doc_id") else [],
        "document_source_run_ids": source_run_ids,
        "exclude_raw_structural_candidates": True,
    }
    preview_settings = get_settings()
    related_evidence_context: dict[str, Any] | None = (
        {} if preview_settings.document_rag_related_evidence_preview_enabled else None
    )
    answerability_runtime_context: dict[str, Any] = {}
    result = run_dual_layer_rag(
        conn,
        question=question,
        scope=scope,
        collection_id=str(context.get("collection_id") or ""),
        authorization_context=authorization_context,
        **(
            {"rerank_fn": keep_retrieval_order}
            if context.get("context_type") == "document_source_qa"
            else {}
        ),
        **(
            {"related_evidence_context": related_evidence_context}
            if related_evidence_context is not None
            else {}
        ),
        answerability_runtime_context=answerability_runtime_context,
    )
    # Parsed table/figure text is intentionally excluded from prose RAG so it
    # cannot be rewritten as an unsupported structural claim.  If prose RAG
    # genuinely found no answer, allow one existing original-page path to run
    # only when the Document IR itself provides a strong content anchor.  This
    # lets numeric or paraphrased variants (for example RSI >20 vs RSI >13) reach
    # the source image without turning every unrelated RAG miss into a VLM call.
    rag_answerability = str(result.get("answerability") or "")
    rag_contract = str(result.get("contract_version") or "")
    rag_decision_ok = (
        str(result.get("decision_status") or "") == "ok"
        if rag_contract == V2_CONTRACT_VERSION
        else str(result.get("answer_status") or "")
        not in {"generation_error", "retrieval_error"}
    )
    evidence_review_required = (
        str(result.get("answer_status") or "") == "evidence_review_required"
    )
    if rag_answerability == "none" and rag_decision_ok and not evidence_review_required:
        require_direct_access()
        visual_answer = resolve_visual_page_question(
            conn,
            context,
            question,
            kind="flow",
            require_anchor=True,
        )
        if visual_answer is not None:
            return _attach_routing_trace(
                visual_answer,
                structural_disposition=structural_disposition,
                structural_reason=structural_reason,
                visual_attempted=True,
                visual_adopted=True,
                visual_reason="anchored_flow_after_prose_none",
                final_route="flow_visual",
            )
    formatted = fail_closed_if_prose_used_structure(
        _format_dual_layer_answer(result, document_contexts=[context])
    )
    if evidence_review_required:
        public_answer = _attach_related_evidence_preview_to_public_answer(
            formatted,
            final_route="prose_rag",
            runtime_context=related_evidence_context,
        )
        if structural_mode == "shadow":
            public_answer = _attach_structural_shadow_audit(
                public_answer,
                proposed=structural_answer,
                disposition=shadow_disposition,
                reason=structural_reason,
                validation_status=structural_validation_status,
                source_identity_hashes=(
                    _structural_source_identity_hashes(validated_structural_answer)
                    if structural_validation_status == "valid"
                    else []
                ),
            )
        result_trace = (
            result.get("routing_trace")
            if isinstance(result.get("routing_trace"), dict)
            else {}
        )
        return _finalize_evidence_review_answer(
            public_answer,
            routing_updates={
                "structural_disposition": structural_disposition,
                "structural_reason": structural_reason,
                "visual_attempted": False,
                "visual_adopted": False,
                "visual_reason": None,
                "final_route": "prose_rag",
                "retrieval_elapsed_ms": result_trace.get(
                    "retrieval_elapsed_ms", 0
                ),
                "total_elapsed_ms": result_trace.get("total_elapsed_ms", 0),
            },
        )
    public_answer = _attach_routing_trace(
        formatted,
        structural_disposition=structural_disposition,
        structural_reason=structural_reason,
        visual_attempted=bool(rag_answerability == "none" and rag_decision_ok),
        visual_adopted=False,
        visual_reason=(
            "anchored_flow_unavailable"
            if rag_answerability == "none" and rag_decision_ok
            else None
        ),
        final_route="prose_rag",
    )
    public_answer = _attach_related_evidence_preview_to_public_answer(
        public_answer,
        final_route="prose_rag",
        runtime_context=related_evidence_context,
    )
    public_answer = _attach_answerability_runtime_telemetry_to_public_answer(
        public_answer,
        runtime_context=answerability_runtime_context,
    )
    if structural_mode == "shadow":
        public_answer = _attach_structural_shadow_audit(
            public_answer,
            proposed=structural_answer,
            disposition=shadow_disposition,
            reason=structural_reason,
            validation_status=structural_validation_status,
            source_identity_hashes=(
                _structural_source_identity_hashes(validated_structural_answer)
                if structural_validation_status == "valid"
                else []
            ),
        )
    return public_answer


def build_multi_document_grounded_answer(
    conn: Any,
    context: dict[str, Any],
    question: str,
    *,
    per_document_limit: int = 3,
    total_limit: int = 10,
    actor_user_id: str = "",
    session_id: str = "",
) -> dict[str, Any]:
    actor = str(actor_user_id or "").strip()
    session_key = str(session_id or "").strip()
    session_row = fetch_one(
        conn,
        "SELECT user_id FROM chat_sessions WHERE session_id=%s",
        (session_key,),
    ) if session_key else None
    if not actor or not session_row or str(session_row.get("user_id") or "") != actor:
        raise ValueError("document_retrieval_authorization_required")
    from app.services.document_retrieval_gateway import AuthorizationContext

    authorization_context = AuthorizationContext(
        kind="user_chat",
        actor_user_id=actor,
        session_id=session_key,
    )
    documents = context.get("documents")
    if context.get("context_type") != "distilled_document_set_qa" or not isinstance(documents, list):
        raise ValueError("document_set_context_invalid")
    distilled_doc_ids: list[str] = []
    ordinary_doc_ids: list[str] = []
    ordinary_doc_pairs: list[tuple[str, str]] = []
    source_run_ids: list[str] = []
    legacy_source_run_ids: list[str] = []
    legacy_collection_ids: list[str] = []
    for document in documents:
        if not isinstance(document, dict):
            continue
        kb_doc_id = str(document.get("kb_doc_id") or "").strip()
        collection_id = str(document.get("collection_id") or "").strip()
        if kb_doc_id:
            distilled_doc_ids.append(kb_doc_id)
        elif collection_id:
            legacy_collection_ids.append(collection_id)
        source_run_id = str(document.get("source_run_id") or "").strip()
        source_document_id = str(document.get("source_document_id") or "").strip()
        parse_run_id = str(document.get("parse_run_id") or "").strip()
        if source_document_id and parse_run_id:
            ordinary_doc_ids.append(source_document_id)
            ordinary_doc_pairs.append((source_document_id, parse_run_id))
        if source_run_id:
            source_run_ids.append(source_run_id)
            continue
        legacy_run_id = str(document.get("run_id") or "").strip()
        if (
            re.fullmatch(r"[A-Za-z0-9._-]+", legacy_run_id)
            and legacy_run_id not in {".", ".."}
        ):
            legacy_source_run_ids.append(legacy_run_id)

    # Legacy ensure may read workbench artifacts, build/write Document IR,
    # embed, and mutate both PG and Qdrant.  Authorize the complete frozen set
    # first through the same trusted gateway used by retrieval; a stale session
    # whose library ACL was revoked must stop before even resolving a workbench
    # path.
    if legacy_source_run_ids:
        from app.services.document_retrieval_gateway import (
            RequestedScope,
            authorize_document_source_index_runs,
        )

        authorized_legacy_runs = authorize_document_source_index_runs(
            conn,
            authorization_context=authorization_context,
            requested_scope=RequestedScope(
                document_source_run_ids=tuple(
                    dict.fromkeys(legacy_source_run_ids)
                ),
            ),
        )
        for legacy_run_id in authorized_legacy_runs:
            run_dir = _workbench_run_dir(legacy_run_id)
            if run_dir is None:
                continue
            try:
                receipt = ensure_document_source_index(run_dir)
            except Exception:  # noqa: BLE001 - legacy selected documents remain usable
                continue
            if receipt.get("retrieval_mode") in {"hybrid", "lexical_only"}:
                source_run_ids.append(run_dir.name)

    # D10: rebuilt documents answer from their canonical active KB projection;
    # only documents still awaiting rebuild keep their document_source run.
    canonical_doc_ids, remaining_source_run_ids = resolve_canonical_source_scope(
        conn, source_run_ids
    )
    canonical_doc_ids = list(dict.fromkeys([*canonical_doc_ids, *ordinary_doc_ids]))
    ordinary_doc_pairs = list(dict.fromkeys(ordinary_doc_pairs))
    seen_structural_owners: set[tuple[str, str]] = set()
    structural_mode = _structural_qa_mode()
    # Preserve one entry per selected position. Duplicate and non-canonical
    # contexts are coverage facts, not equivalent to an attempted not-found.
    structural_entries: list[dict[str, Any]] = []
    for selected_index, selected_document in enumerate(documents):
        document = dict(selected_document) if isinstance(selected_document, dict) else {}
        context_class = _multi_structural_context_class(
            selected_document,
            seen_exact_owners=seen_structural_owners,
        )
        is_exact = context_class == "exact_canonical"
        structural_entries.append(
            {
                "selected_index": selected_index,
                "document_identity_hash": _structural_document_identity_hash(
                    document,
                    selected_index=selected_index,
                    context_class=context_class,
                ),
                "context_class": context_class,
                "attempted": False,
                "attempt_status": "pending" if is_exact else "not_attempted",
                "validation_status": "pending" if is_exact else "not_attempted",
                "proposed_answerability": "none",
                "retrieval_path": "",
                "disposition": "pending" if is_exact else "not_attempted",
                "reason": (
                    "structural_context_pending"
                    if is_exact
                    else _multi_structural_not_attempted_reason(context_class)
                ),
                "source_identity_hashes": [],
                "status": "pending" if is_exact else "not_attempted",
                "answer": None,
                "_document_context": document,
            }
        )

    exact_structural_entries = [
        item
        for item in structural_entries
        if item.get("context_class") == "exact_canonical"
    ]
    if structural_mode != "off" and exact_structural_entries:
        # Resolve the full selected ACL before the first structural read. A
        # mixed context may block structural direct, but it must never be
        # silently omitted from the authorization boundary.
        all_selected_doc_ids = list(
            dict.fromkeys(
                [
                    *canonical_doc_ids,
                    *distilled_doc_ids,
                    *[
                        str(document.get("source_document_id") or "").strip()
                        for document in documents
                        if isinstance(document, dict)
                        and str(document.get("source_document_id") or "").strip()
                    ],
                ]
            )
        )
        _require_direct_document_access(
            conn,
            authorization_context=authorization_context,
            requested_doc_ids=all_selected_doc_ids,
            requested_source_run_ids=remaining_source_run_ids,
            pinned_doc_pairs=ordinary_doc_pairs,
        )
        for entry in exact_structural_entries:
            document = dict(entry["_document_context"])
            proposed = resolve_structural_question(conn, document, question)
            admission = _validate_structural_answer_for_admission(
                conn,
                question=question,
                answer=proposed,
                document_contexts=[document],
            )
            validated_answer = admission.get("answer")
            entry.update(
                attempted=True,
                attempt_status="attempted",
                validation_status=admission["validation_status"],
                proposed_answerability=str(
                    (proposed or {}).get("answerability") or "none"
                ),
                retrieval_path=str((proposed or {}).get("retrieval_path") or ""),
                disposition=admission["disposition"],
                reason=admission["reason"],
                source_identity_hashes=(
                    _structural_source_identity_hashes(validated_answer)
                    if admission["validation_status"] == "valid"
                    else []
                ),
                status=admission["status"],
                answer=validated_answer,
            )

    structural_disposition = "disabled" if structural_mode == "off" else "not_found"
    structural_reason = "structural_qa_disabled" if structural_mode == "off" else "no_structural_answer"
    if structural_mode == "shadow":
        structural_disposition = "shadow"
        coverage_reason = _multi_structural_coverage_reason(structural_entries)
        if coverage_reason is not None:
            structural_reason = coverage_reason
        else:
            observed = next(
                (
                    item
                    for item in structural_entries
                    if item.get("status") != "not_found"
                ),
                None,
            )
            structural_reason = str(
                (observed or {}).get("reason") or "no_structural_answer"
            )
    elif structural_mode == "active":
        winners = [
            item
            for item in structural_entries
            if item.get("status") == "admitted_terminal" and isinstance(item.get("answer"), dict)
        ]
        relevant_others = [
            item
            for item in structural_entries
            if item not in winners and item.get("status") != "not_found"
        ]
        coverage_reason = _multi_structural_coverage_reason(structural_entries)
        if coverage_reason is not None:
            structural_disposition = "rejected"
            structural_reason = coverage_reason
        elif len(winners) > 1:
            structural_disposition = "rejected"
            structural_reason = "multi_document_structural_ambiguous"
        elif winners and relevant_others:
            structural_disposition = "rejected"
            structural_reason = "multi_document_structural_merge_unsupported"
        elif (
            len(winners) == 1
            and not relevant_others
            and _multi_structural_winner_has_exact_owner(winners[0])
        ):
            winner = dict(winners[0]["answer"])
            return _finalize_public_structural_answer(
                _project_public_structural_answer(
                    validated_answer=winner,
                    document_contexts=[
                        document
                        for document in documents
                        if isinstance(document, dict)
                    ],
                ),
                routing_updates={
                    "structural_disposition": "terminal",
                    "structural_reason": str(
                        winners[0].get("reason")
                        or "multi_document_unique_structural_owner"
                    ),
                    "final_route": "structural",
                },
            )
        elif winners:
            structural_disposition = "rejected"
            structural_reason = "multi_document_structural_merge_unsupported"
        else:
            rejected = next(
                (item for item in structural_entries if item.get("status") == "rejected"),
                None,
            )
            non_direct = next(
                (item for item in structural_entries if item.get("status") == "non_direct"),
                None,
            )
            if rejected is not None:
                structural_disposition = "rejected"
                structural_reason = str(rejected.get("reason") or "structural_result_invalid")
            elif non_direct is not None:
                structural_disposition = "candidate_only"
                structural_reason = "structural_non_direct"

    preview_settings = get_settings()
    related_evidence_context: dict[str, Any] | None = (
        {} if preview_settings.document_rag_related_evidence_preview_enabled else None
    )
    answerability_runtime_context: dict[str, Any] = {}
    result = run_dual_layer_rag(
        conn,
        question=question,
        scope={
            "ordinary_kb_doc_ids": canonical_doc_ids,
            "ordinary_kb_doc_pairs": ordinary_doc_pairs,
            "distilled_kb_doc_ids": list(dict.fromkeys(distilled_doc_ids)),
            "document_source_run_ids": remaining_source_run_ids,
            "legacy_collection_ids": list(dict.fromkeys(legacy_collection_ids)),
            "exclude_raw_structural_candidates": True,
        },
        top_k=max(1, min(int(total_limit), max(1, int(per_document_limit)) * len(documents))),
        authorization_context=authorization_context,
        **(
            {"related_evidence_context": related_evidence_context}
            if related_evidence_context is not None
            else {}
        ),
        answerability_runtime_context=answerability_runtime_context,
    )
    public_answer = fail_closed_if_prose_used_structure(
        _format_dual_layer_answer(
            result,
            selected_document_count=len(documents),
            document_contexts=[
                document for document in documents if isinstance(document, dict)
            ],
        )
    )
    evidence_review_required = (
        str(result.get("answer_status") or "") == "evidence_review_required"
    )
    if evidence_review_required:
        public_answer = _attach_related_evidence_preview_to_public_answer(
            public_answer,
            final_route="prose_rag",
            runtime_context=related_evidence_context,
        )
        if structural_mode == "shadow":
            public_answer = _attach_multi_structural_shadow_audit(
                public_answer,
                entries=structural_entries,
            )
        result_trace = (
            result.get("routing_trace")
            if isinstance(result.get("routing_trace"), dict)
            else {}
        )
        return _finalize_evidence_review_answer(
            public_answer,
            routing_updates={
                "structural_disposition": structural_disposition,
                "structural_reason": structural_reason,
                "final_route": "prose_rag",
                "retrieval_elapsed_ms": result_trace.get(
                    "retrieval_elapsed_ms", 0
                ),
                "total_elapsed_ms": result_trace.get("total_elapsed_ms", 0),
            },
        )
    public_answer = _attach_routing_trace(
        public_answer,
        structural_disposition=structural_disposition,
        structural_reason=structural_reason,
        final_route="prose_rag",
    )
    public_answer = _attach_related_evidence_preview_to_public_answer(
        public_answer,
        final_route="prose_rag",
        runtime_context=related_evidence_context,
    )
    public_answer = _attach_answerability_runtime_telemetry_to_public_answer(
        public_answer,
        runtime_context=answerability_runtime_context,
    )
    if structural_mode == "shadow":
        public_answer = _attach_multi_structural_shadow_audit(
            public_answer,
            entries=structural_entries,
        )
    return public_answer


def _normalized_source_text(value: Any) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def _raw_text_hash(value: Any) -> str:
    return "sha256:" + hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def _scoped_structural_blocks(run_dir: Path | None) -> dict[str, dict[str, Any]]:
    if run_dir is None:
        return {}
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


def _document_source_record(
    conn: Any,
    *,
    source_run_id: str,
    paragraph_id: str,
    run_dir: Path | None,
) -> dict[str, Any] | None:
    if not paragraph_id:
        return None
    from app.retrieval.pg_fts import get_retrieval_chunks_table

    table_name = get_retrieval_chunks_table()
    row = fetch_one(
        conn,
        # The canonical column is `chunk_text`; the record contract this
        # function returns — shared with the filesystem fallback below — is
        # `text`. Alias so both return shapes stay identical.
        f"""SELECT run_id,file_id,page_no,paragraph_id,chunk_text AS text
            FROM {table_name}
            WHERE run_id=%s AND source_scope='document_source'
              AND paragraph_id=%s AND is_searchable IS TRUE
            ORDER BY chunk_id LIMIT 1""",
        (source_run_id, paragraph_id),
    )
    if row:
        return row
    if run_dir is None:
        return None
    ir_path = run_dir / "document_ir.json"
    manifest_path = run_dir / "source_manifest.json"
    if not ir_path.is_file() or not manifest_path.is_file():
        return None
    from app.services.document_source_retrieval_service import build_document_source_chunks

    document_ir = json.loads(ir_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    chunks = build_document_source_chunks(
        document_ir,
        run_id=run_dir.name,
        document_id=str(manifest.get("document_id") or ""),
        file_id=str(manifest.get("source_file_id") or ""),
    )
    return next((chunk for chunk in chunks if str(chunk.get("paragraph_id") or "") == paragraph_id), None)


def _v2_owner_context_for_source(
    document_id: str,
    document_contexts: list[dict[str, Any]],
) -> dict[str, Any]:
    owners = [
        context
        for context in document_contexts
        if isinstance(context, dict)
        and str(context.get("document_id") or "") == document_id
    ]
    if len(owners) != 1:
        raise ValueError("document_source_identity_mismatch")
    return owners[0]


def _canonical_source_chunk(
    conn: Any,
    *,
    doc_id: str,
    run_id: str,
    projection_id: str,
    chunk_id: str,
) -> dict[str, Any] | None:
    from app.retrieval.pg_fts import get_retrieval_chunks_table

    table_name = get_retrieval_chunks_table()
    return fetch_one(
        conn,
        # Same record contract as `_document_source_record`: alias the stored
        # `chunk_text` column to `text`.
        f"""SELECT c.chunk_id,c.doc_id,c.run_id,c.projection_id,c.page_no,
                   c.paragraph_id,c.chunk_text AS text
            FROM {table_name} c
            JOIN kb_documents d ON d.doc_id=c.doc_id
            WHERE c.source_scope='kb' AND c.doc_id=%s AND c.run_id=%s
              AND c.projection_id=%s AND c.chunk_id=%s
              AND {exclude_figure_text_sql("c.source_ref_json")}
              AND d.active_parse_run_id=c.run_id
              AND d.active_retrieval_projection_id=c.projection_id
              AND c.is_searchable IS TRUE AND c.lifecycle_status='active'
            LIMIT 1""",
        (doc_id, run_id, projection_id, chunk_id),
    )


def _load_v2_answer_source(
    conn: Any,
    *,
    answer: dict[str, Any],
    source_key: str,
    document_contexts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Resolve one V2 source identity inside its own pinned owner context."""

    for citation in answer.get("knowledge_citations") or []:
        if not isinstance(citation, dict):
            continue
        for ref in citation.get("source_refs") or []:
            if not isinstance(ref, dict) or str(ref.get("source_key") or "") != source_key:
                continue
            if _v2_approved_source_key(ref) != source_key:
                raise ValueError("document_source_identity_mismatch")
            context = _v2_owner_context_for_source(
                str(ref.get("document_id") or ""), document_contexts
            )
            quote_text = str(ref.get("quote_text") or "")
            if not quote_text or quote_hash(quote_text) != str(ref.get("quote_hash") or ""):
                raise ValueError("document_source_hash_mismatch")
            excerpt = str(ref.get("matched_excerpt") or quote_text)
            if _normalized_source_text(excerpt) not in _normalized_source_text(quote_text):
                raise ValueError("document_source_hash_mismatch")
            owner_run_dir = _workbench_run_dir(context.get("run_id"))
            blocks = _scoped_structural_blocks(
                owner_run_dir if owner_run_dir and owner_run_dir.is_dir() else None
            )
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
                        "document_id": str(context.get("document_id") or ""),
                        "page_no": block.get("page_no") or ref.get("page_no"),
                        "paragraph_id": block.get("paragraph_id") or ref.get("paragraph_id"),
                        "locator": block.get("locator") or ref.get("section"),
                        "source_role": block.get("source_role"),
                        "quote_hash": ref.get("quote_hash"),
                        "matched_excerpt": excerpt,
                    }
            return {
                "source_key": source_key,
                "source_kind": "approved_evidence",
                "trust_label": "原文证据",
                "source_text": quote_text,
                "complete_block_available": False,
                "document_id": str(context.get("document_id") or ""),
                "page_no": ref.get("page_no"),
                "paragraph_id": ref.get("paragraph_id"),
                "locator": ref.get("section"),
                "quote_hash": ref.get("quote_hash"),
                "matched_excerpt": excerpt,
            }

    for match in answer.get("raw_block_matches") or []:
        if not isinstance(match, dict) or str(match.get("source_key") or "") != source_key:
            continue
        if _v2_raw_source_key(match) != source_key:
            raise ValueError("document_source_identity_mismatch")
        context = _v2_owner_context_for_source(
            str(match.get("document_id") or ""), document_contexts
        )
        snapshot = str(match.get("quote_text") or "")
        if not snapshot or _raw_text_hash(snapshot) != str(match.get("raw_text_hash") or ""):
            raise ValueError("document_source_hash_mismatch")
        excerpt = str(match.get("matched_excerpt") or "")
        if not excerpt or _normalized_source_text(excerpt) not in _normalized_source_text(snapshot):
            raise ValueError("document_source_hash_mismatch")
        bucket = str(match.get("source_bucket") or "")
        if bucket == "ordinary_kb":
            if str(match.get("doc_id") or "") != str(
                context.get("source_document_id") or ""
            ) or str(match.get("run_id") or "") != str(context.get("parse_run_id") or ""):
                raise ValueError("document_source_identity_mismatch")
            if not str(match.get("projection_id") or "").strip():
                raise ValueError("document_source_identity_mismatch")
            record = _canonical_source_chunk(
                conn,
                doc_id=str(match.get("doc_id") or ""),
                run_id=str(match.get("run_id") or ""),
                projection_id=str(match.get("projection_id") or ""),
                chunk_id=str(match.get("chunk_id") or ""),
            )
        else:
            if str(match.get("run_id") or "") != str(context.get("source_run_id") or ""):
                raise ValueError("document_source_identity_mismatch")
            owner_run_dir = _workbench_run_dir(context.get("source_run_id"))
            record = _document_source_record(
                conn,
                source_run_id=str(match.get("run_id") or ""),
                paragraph_id=str(match.get("paragraph_id") or ""),
                run_dir=owner_run_dir if owner_run_dir and owner_run_dir.is_dir() else None,
            )
        if not record:
            raise ValueError("document_source_not_found")
        record_text = str(record.get("text") or "")
        if _raw_text_hash(record_text) != str(match.get("raw_text_hash") or ""):
            raise ValueError("document_source_hash_mismatch")
        if _normalized_source_text(excerpt) not in _normalized_source_text(record_text):
            raise ValueError("document_source_hash_mismatch")
        return {
            "source_key": source_key,
            "source_kind": "raw_locator",
            "trust_label": "文献原文",
            "source_text": record_text,
            "complete_block_available": True,
            "document_id": str(context.get("document_id") or ""),
            "page_no": record.get("page_no"),
            "paragraph_id": record.get("paragraph_id"),
            "locator": match.get("locator"),
            "source_role": match.get("source_role"),
            "raw_text_hash": str(match.get("raw_text_hash") or ""),
            "matched_excerpt": excerpt,
        }
    raise ValueError("document_source_not_found")


def _load_grounded_fact_answer_source(
    conn: Any,
    *,
    answer: dict[str, Any],
    source_key: str,
    session_id: str,
    user_id: str,
    role: str,
) -> dict[str, Any]:
    from app.services.grounded_extraction.chat_projection import (
        GROUNDED_CHAT_CONTRACT_VERSION,
    )
    from app.services.grounded_extraction.runtime_sources import (
        load_runtime_source,
        normalize_file_sha256,
    )
    from app.services.object_access_policy import check_object_read_access
    from app.services.run_artifact_service import ensure_run_read_access

    if str(answer.get("contract_version") or "") != GROUNDED_CHAT_CONTRACT_VERSION:
        raise ValueError("document_source_not_found")
    matched_ref: dict[str, Any] | None = None
    for citation in answer.get("knowledge_citations") or []:
        if not isinstance(citation, dict):
            continue
        for ref in citation.get("source_refs") or []:
            if isinstance(ref, dict) and str(ref.get("source_key") or "") == source_key:
                if matched_ref is None:
                    matched_ref = ref
                else:
                    identity_keys = ("run_id", "file_id", "file_sha256", "unit_id", "unit_hash", "parser_version")
                    if any(str(matched_ref.get(key) or "") != str(ref.get(key) or "") for key in identity_keys):
                        raise ValueError("document_source_identity_mismatch")
    if matched_ref is None:
        raise ValueError("document_source_not_found")
    run_id = str(matched_ref.get("run_id") or "")
    file_id = str(matched_ref.get("file_id") or "")
    if not run_id or not file_id:
        raise ValueError("document_source_identity_mismatch")
    ensure_run_read_access(conn, run_id=run_id, user_id=user_id, role=role)
    run = fetch_one(
        conn,
        "SELECT input_files_json,options_json,parent_run_id FROM general_runs WHERE run_id=%s",
        (run_id,),
    )
    if not run:
        raise ValueError("document_source_not_found")
    options = _loads(run.get("options_json"), {})
    bound_session_id = str(options.get("chat_session_id") or "") if isinstance(options, dict) else ""
    if not bound_session_id and run.get("parent_run_id"):
        parent = fetch_one(
            conn,
            "SELECT options_json FROM general_runs WHERE run_id=%s",
            (str(run.get("parent_run_id") or ""),),
        )
        parent_options = _loads((parent or {}).get("options_json"), {})
        if isinstance(parent_options, dict):
            bound_session_id = str(parent_options.get("chat_session_id") or "")
    if bound_session_id != session_id:
        raise ValueError("document_source_identity_mismatch")
    input_files = _loads((run or {}).get("input_files_json"), [])
    if not isinstance(input_files, list) or file_id not in {str(item) for item in input_files}:
        raise ValueError("document_source_identity_mismatch")
    file_row = fetch_one(
        conn,
        "SELECT file_id,file_sha256,lifecycle_status FROM files WHERE file_id=%s",
        (file_id,),
    )
    if not file_row or str(file_row.get("lifecycle_status") or "") != "active":
        raise ValueError("source_unavailable")
    acl_error = check_object_read_access(
        conn,
        table_name="files",
        id_column="file_id",
        id_value=file_id,
        user_id=user_id,
        role=role,
    )
    if acl_error:
        raise ValueError("document_source_access_denied")
    expected_file_sha = normalize_file_sha256(str(matched_ref.get("file_sha256") or ""))
    if normalize_file_sha256(str(file_row.get("file_sha256") or "")) != expected_file_sha:
        raise ValueError("document_source_hash_mismatch")
    packet = load_runtime_source(
        run_id=run_id,
        source_key=source_key,
        expected_file_id=file_id,
        expected_file_sha256=expected_file_sha,
        expected_unit_hash=str(matched_ref.get("unit_hash") or ""),
    )
    quote_text = str(matched_ref.get("quote_text") or "")
    from app.parsing.native_document_packet import sha256_uri
    if not quote_text or sha256_uri(quote_text) != str(matched_ref.get("quote_hash") or ""):
        raise ValueError("document_source_hash_mismatch")
    try:
        start = int(matched_ref.get("raw_start_offset"))
        end = int(matched_ref.get("raw_end_offset"))
    except (TypeError, ValueError) as exc:
        raise ValueError("document_source_identity_mismatch") from exc
    if start < 0 or end <= start or packet.text[start:end] != quote_text:
        raise ValueError("document_source_hash_mismatch")
    return {
        "source_key": source_key,
        "source_kind": "runtime_source",
        "trust_label": "已校验原文",
        "source_text": packet.text,
        "complete_block_available": True,
        "page_no": packet.page_no,
        "page_semantics": packet.page_semantics,
        "locator": packet.structural_path,
        "quote_hash": matched_ref.get("quote_hash"),
        "matched_excerpt": quote_text,
    }


def load_document_answer_source(
    conn: Any,
    *,
    session_id: str,
    message_id: str,
    source_key: str,
    run_dir: Path | None,
    source_run_id: str = "",
    document_contexts: list[dict[str, Any]] | None = None,
    user_id: str = "",
    role: str = "",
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
    from app.services.grounded_extraction.chat_projection import (
        GROUNDED_CHAT_CONTRACT_VERSION,
    )
    if str(answer.get("contract_version") or "") == GROUNDED_CHAT_CONTRACT_VERSION:
        if not user_id:
            raise ValueError("document_source_access_denied")
        return _load_grounded_fact_answer_source(
            conn,
            answer=answer,
            source_key=source_key,
            session_id=session_id,
            user_id=user_id,
            role=role,
        )
    if str(answer.get("contract_version") or "") == STRUCTURAL_ANSWER_CONTRACT:
        matched = [
            item for item in answer.get("raw_block_matches") or []
            if isinstance(item, dict) and str(item.get("source_key") or "") == source_key
        ]
        if len(matched) != 1:
            raise ValueError("document_source_not_found")
        return validate_structural_source(
            conn,
            source=matched[0],
            document_contexts=list(document_contexts or []),
        )
    if str(answer.get("contract_version") or "") == VISUAL_PAGE_QA_CONTRACT:
        matched = [
            item for item in answer.get("raw_block_matches") or []
            if isinstance(item, dict) and str(item.get("source_key") or "") == source_key
        ]
        if len(matched) != 1:
            raise ValueError("document_source_not_found")
        return validate_visual_page_source(
            conn,
            source=matched[0],
            document_contexts=list(document_contexts or []),
        )
    if str(answer.get("contract_version") or "") == V2_CONTRACT_VERSION:
        return _load_v2_answer_source(
            conn,
            answer=answer,
            source_key=source_key,
            document_contexts=list(document_contexts or []),
        )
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
        selected_text = str(match.get("quote_text") or match.get("matched_excerpt") or "")
        selected_hash = _raw_text_hash(selected_text)
        if selected_hash != str(match.get("raw_text_hash") or ""):
            raise ValueError("document_source_hash_mismatch")
        block = blocks.get(str(match.get("block_id") or ""))
        if block:
            block_text = str(block.get("text") or "")
            stored_hash = str(block.get("raw_text_hash") or "")
            if stored_hash and _raw_text_hash(block_text) != stored_hash:
                raise ValueError("document_source_hash_mismatch")
            if _normalized_source_text(selected_text) not in _normalized_source_text(block_text):
                raise ValueError("document_source_hash_mismatch")
            return {
                "source_key": source_key,
                "source_kind": "raw_locator",
                "trust_label": "文献原文",
                "source_text": block_text,
                "complete_block_available": True,
                "page_no": block.get("page_no"),
                "paragraph_id": block.get("paragraph_id") or match.get("paragraph_id"),
                "locator": block.get("locator") or match.get("locator"),
                "source_role": block.get("source_role"),
                "raw_text_hash": selected_hash,
            }
        source_record = _document_source_record(
            conn,
            source_run_id=source_run_id,
            paragraph_id=str(match.get("paragraph_id") or ""),
            run_dir=run_dir,
        )
        if not source_record or _raw_text_hash(source_record.get("text")) != selected_hash:
            raise ValueError("document_source_not_found")
        return {
            "source_key": source_key,
            "source_kind": "raw_locator",
            "trust_label": "文献原文",
            "source_text": str(source_record.get("text") or ""),
            "complete_block_available": True,
            "page_no": source_record.get("page_no"),
            "paragraph_id": source_record.get("paragraph_id"),
            "locator": match.get("locator"),
            "source_role": match.get("source_role"),
            "raw_text_hash": selected_hash,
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
    controlled_publication = (
        artifact.get("controlled_excerpt_publication")
        if isinstance(artifact, dict)
        else None
    )
    if not isinstance(artifact, dict) or (
        not isinstance(artifact.get("document_grounded_answer"), dict)
        and not isinstance(controlled_publication, dict)
    ):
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
        issue_type = str(case_type)
        stored_note = normalized_note
        if (
            context.get("context_type")
            not in {"document_source_qa", "controlled_document_scope_qa"}
            and not isinstance(controlled_publication, dict)
        ):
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
