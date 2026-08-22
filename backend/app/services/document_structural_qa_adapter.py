"""Deterministic table/flow execution over one pinned Document IR.

The adapter is intentionally narrower than prose RAG.  It answers only when a
question can be reduced to exact matrix coordinates or accepted graph edges.
Every public claim carries an immutable parse/IR/slot-or-edge identity; unknown
cells and unreviewed graphs remain fail-closed.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import unicodedata
from collections import OrderedDict, deque
from pathlib import Path
from typing import Any

from app.core.database import fetch_all, fetch_one
from app.services.document_ir_repository_service import DocumentIrRepositoryError, load_document_ir
from app.services.document_retrieval_projection_repository_service import (
    RetrievalProjectionRepositoryError,
    load_retrieval_projection,
)
from app.services.document_structure_annotation_repository_service import (
    StructureAnnotationRepositoryError,
    load_structure_annotation,
)
from app.services.document_structure_contract import (
    CELL_MERGED_INHERITED,
    CELL_PARSE_UNKNOWN,
    CELL_SOURCE_BLANK,
    CELL_SOURCE_VALUE,
    GRAPH_REVIEWABLE_STATUSES,
    TABLE_MATRIX_SAFE,
    validate_figure_graph,
)
from app.services.document_structural_receipt_service import (
    StructuralReceiptError,
    canonical_structural_scope,
    issue_structural_lookup_receipt,
    issue_structural_receipt,
    structural_limitation,
    structural_result,
)
from app.services.document_structural_exhaustive_service import (
    exact_anchor_selector_from_question,
    execute_section_or_list_exhaustive,
)
from app.services.document_structural_qa_guard import (
    StructuralAnswerGuardError,
    assert_structural_completeness_language,
    classify_structural_question,
)


STRUCTURAL_ANSWER_CONTRACT = "document_structure_answer/v1"
_TABLE_EXPLICIT_RE = re.compile(
    r"表格|表中|表内|第\s*[一二三四五六七八九十0-9-]+\s*表|表\s*\d+(?:\s*[-－]\s*\d+)?|"
    r"单元格|行列|哪一列|哪一行|源表.*空白|空白格|矩阵"
)
_TABLE_NUMBER_QUERY_RE = re.compile(
    r"(?:表|Tab)\s*\d+(?:\s*[-－]\s*\d+)?",
    re.IGNORECASE,
)
_FLOW_EXPLICIT_RE = re.compile(
    r"流程图|诊疗流程|治疗流程|处理流程|临床路径|箭头|分支|路径|节点|流转|决策框|"
    r"如果.*(?:然后|下一步)|先.*再.*(?:处理|进入)"
)
_REVERSE_RE = re.compile(r"哪些|哪几|全部|所有|列出|分别有|有哪")
_COMPARE_RE = re.compile(r"比较|对比|区别|分别|口服.*注射|注射.*口服")
_ROW_POSITIVE_COLUMN_RE = re.compile(
    r"适应[证症]|适用范围|用途|用于哪些(?:疾病|病症|情况)|治疗哪些(?:疾病|病症|情况)"
)
_NATURAL_INDICATION_USE_RE = re.compile(r"(?:可|可以|能|能够)?用于")
_TABLE_ROLE_PATTERNS: dict[str, re.Pattern[str]] = {
    "indications": re.compile(r"适应[证症]|indications?", re.IGNORECASE),
}
_TABLE_QUERY_ROLE_PATTERNS: dict[str, re.Pattern[str]] = {
    "indications": re.compile(
        r"适应[证症]|适用范围|适用于|用途|用于哪些(?:疾病|病症|情况)|治疗哪些(?:疾病|病症|情况)",
        re.IGNORECASE,
    ),
}
_DOSAGE_FORM_PATTERNS: dict[str, re.Pattern[str]] = {
    "oral": re.compile(r"口服|oral", re.IGNORECASE),
    "injection": re.compile(r"注射|静脉|针剂|injection|intravenous", re.IGNORECASE),
}
_POSITIVE_MARKER_RE = re.compile(
    r"^(?:\+|＋|√|✓|✔|yes|是|有|适用|推荐)(?:\s*(?:\^\s*\{?\s*[a-z0-9]+\s*\}?|[a-z0-9]+))?$",
    re.IGNORECASE,
)
_NEGATIVE_MARKER_RE = re.compile(r"^(?:-|－|—|–|−|no|否|无|不适用)$", re.IGNORECASE)
_INTERSECTION_RE = re.compile(
    r"同时|共同|交集|并且|而且|既.+又|"
    r"(?:都|均)(?:被)?(?:可)?(?:标注|适用|用于|满足|包含|存在|有|为)|"
    r"\bAND\b|\bBOTH\b",
    re.IGNORECASE,
)
_FOOTNOTE_QUERY_RE = re.compile(r"脚注|表注|备注|星号|上标|标记.*(?:表示|含义|意思)|(?:表示|含义|意思).*标记")
_FOOTNOTE_MARKER_RE = re.compile(r"\*{1,4}|[†‡§¶]|[①-⑳]")
_FOOTNOTE_ALPHA_RE = re.compile(r"\^\s*\{?\s*([A-Za-z0-9]+)\s*\}?")
_FOOTNOTE_BARE_ALPHA_RE = re.compile(r"(?:^|[;；])\s*([a-z])\s+(?=[A-Za-z\u4e00-\u9fff])", re.IGNORECASE)
_NEXT_RE = re.compile(r"下一步|之后|后续|分支|流向|走向|箭头")
_FIRST_STEP_RE = re.compile(r"第一步|起始(?:步骤|节点)|开始(?:步骤|节点)|从哪里开始")
_FLOW_DEICTIC_RE = re.compile(r"(?:这|该|本)(?:张)?流程图|图中(?:的)?")
_FLOW_SCOPE_MARKER_RE = re.compile(r"流程图|诊疗流程|治疗流程|处理流程|临床路径")
_FLOW_NODE_ACTION_RE = re.compile(
    r"检查|评估|治疗|改善|用药|监测|诊断|确诊|鉴别|依从性|剂量|停药|手术|"
    r"正常|异常|阳性|阴性|rsi|rfs|ppi|p-cab",
    re.IGNORECASE,
)
_FLOW_RELEVANCE_FRAME_RE = re.compile(
    r"流程图|诊疗流程|治疗流程|处理流程|临床路径|第一步|起始步骤|开始步骤|"
    r"起始节点|开始节点|从哪里开始|下一步|之后|后续|分支|流向|走向|箭头|"
    r"是什么|怎么做|如何处理"
)
_FLOW_TOPIC_GENERIC_RE = re.compile(
    r"患者|就诊后?|症状|相关|诊疗|流程|临床|路径|第一步|下一步|之后|后续|分支|"
    r"流向|走向|箭头|起始|开始|节点|图中|图|"
    r"处理|检查|评估|诊断|治疗|应用|什么|怎么|如何|详细|这个|这张|该|本|"
    r"从|到|的|后|再|里|中|请|问"
)
_PATH_RE = re.compile(r"路径|从.+到|如何到达|经过哪些")
_PUNCT_RE = re.compile(r"[\s，,。．；;：:？?！!、（）()\[\]{}<>《》「」『』\"'“”‘’/\\|*_—-]+")
_PAGE_RE = re.compile(r"(?:第\s*)?(\d+)\s*页")
_CAPTION_STOP_PHRASES = (
    "不同质子泵抑制剂",
    "质子泵抑制剂",
    "不同",
    "适应证",
    "的",
)
_IR_CACHE_MAXSIZE = 8
_IR_CACHE_LOCK = threading.Lock()
_IR_CACHE: OrderedDict[str, tuple[tuple[str, int, int], dict[str, Any]]] = OrderedDict()


def _normalize(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    # Flow nodes often encode thresholds with mathematical symbols while users
    # ask with natural-language comparators.  Preserve the comparator semantics
    # while mapping both spellings onto the same searchable form.
    for pattern, replacement in (
        (r"小于等于|不大于|不超过|至多|<=|≤", "le"),
        (r"大于等于|不小于|不低于|至少|>=|≥", "ge"),
        (r"大于|超过|>", "gt"),
        (r"小于|低于|<", "lt"),
    ):
        text = re.sub(pattern, replacement, text)
    return _PUNCT_RE.sub("", text)


def _comparator_sequence(value: Any) -> tuple[str, ...]:
    """Return ordered comparator tokens after semantic normalization."""
    return tuple(re.findall(r"le|ge|gt|lt", _normalize(value)))


def _raw_hash(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _source_key(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "structure_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _mentioned(question: str, value: Any) -> bool:
    needle = _normalize(value)
    return len(needle) >= 2 and needle in question


def _longest_common_substring_length(left: str, right: str) -> int:
    return len(_longest_common_substring(left, right))


def _longest_common_substring(left: str, right: str) -> str:
    if not left or not right:
        return ""
    previous = [0] * (len(right) + 1)
    best = 0
    best_end = 0
    for left_index, left_char in enumerate(left, start=1):
        current = [0]
        for index, right_char in enumerate(right, start=1):
            value = previous[index - 1] + 1 if left_char == right_char else 0
            current.append(value)
            if value > best:
                best = value
                best_end = left_index
        previous = current
    return left[best_end - best:best_end]


def _flow_figure_relevance(
    question_text: str,
    figure: dict[str, Any],
    nodes: list[dict[str, Any]],
) -> int:
    question = _flow_topic_text(question_text)
    page_no = int(figure.get("page_no") or 0)
    if page_no > 0 and re.search(rf"(?<!\d)(?:第\s*)?{page_no}\s*页(?!\d)", question_text):
        return 100_000
    return _flow_figure_topic_score(question, figure, nodes)


def _flow_figure_topic_score(
    question_topic: str,
    figure: dict[str, Any],
    nodes: list[dict[str, Any]],
) -> int:
    candidates = [
        *(figure.get("caption") or []),
        *(figure.get("note") or []),
        *(node.get("text") for node in nodes),
    ]
    return max(
        (
            _flow_topic_score(question_topic, _flow_topic_text(candidate))
            for candidate in candidates
            if _flow_topic_text(candidate)
        ),
        default=0,
    )


def _flow_topic_text(value: Any) -> str:
    framed = _FLOW_RELEVANCE_FRAME_RE.sub("", str(value or ""))
    return _FLOW_TOPIC_GENERIC_RE.sub("", _normalize(framed))


def _flow_topic_score(question_topic: str, candidate_topic: str) -> int:
    if not question_topic or not candidate_topic:
        return 0
    if len(question_topic) >= 2 and question_topic in candidate_topic:
        return 1_000 + len(question_topic)
    return _longest_common_substring_length(question_topic, candidate_topic)


def _flow_node_anchor_score(question_text: str, node_text: Any) -> int:
    question = _normalize(_FLOW_RELEVANCE_FRAME_RE.sub("", question_text))
    node = _normalize(_FLOW_RELEVANCE_FRAME_RE.sub("", str(node_text or "")))
    if not question or not node:
        return 0
    question_comparators = _comparator_sequence(question_text)
    node_comparators = _comparator_sequence(node_text)
    if (question_comparators or node_comparators) and question_comparators != node_comparators:
        return 0
    if len(node) >= 2 and node in question:
        return 1_000 + len(node)
    return _longest_common_substring_length(question, node)


def _flow_node_anchor_fragment(question_text: str, node_text: Any) -> str:
    question = _normalize(_FLOW_RELEVANCE_FRAME_RE.sub("", question_text))
    node = _normalize(_FLOW_RELEVANCE_FRAME_RE.sub("", str(node_text or "")))
    if not question or not node:
        return ""
    question_comparators = _comparator_sequence(question_text)
    node_comparators = _comparator_sequence(node_text)
    if (question_comparators or node_comparators) and question_comparators != node_comparators:
        return ""
    if len(node) >= 2 and node in question:
        return node
    return _longest_common_substring(question, node)


def _flow_residual_topic(question_text: str, exact_nodes: list[dict[str, Any]]) -> str:
    residual = _normalize(_FLOW_RELEVANCE_FRAME_RE.sub("", question_text))
    for node in exact_nodes:
        normalized_node = _normalize(
            _FLOW_RELEVANCE_FRAME_RE.sub("", str(node.get("text") or ""))
        )
        if normalized_node:
            residual = residual.replace(normalized_node, "")
    return _FLOW_TOPIC_GENERIC_RE.sub("", residual)


def _flow_node_query_text(question_text: str) -> str:
    """Keep node anchors after an explicit flow-scope marker.

    In "咽喉反流性疾病诊疗流程中，客观检查的下一步", text before
    "诊疗流程" names the figure topic while text after it names the node.  This
    boundary is stable even when the upload filename or figure caption is not.
    """
    matches = list(_FLOW_SCOPE_MARKER_RE.finditer(question_text))
    if not matches:
        return question_text
    tail = question_text[matches[-1].end():]
    return re.sub(r"^[图的中里内：:，,、\s]+", "", tail)


def _flow_pre_scope_text(question_text: str) -> str:
    matches = list(_FLOW_SCOPE_MARKER_RE.finditer(question_text))
    if not matches:
        return ""
    return question_text[:matches[-1].start()]


def _flow_relevance_is_strong(score: int) -> bool:
    return score >= 1_002 or score >= 3


def select_structural_visual_page(
    ir: dict[str, Any],
    question_text: str,
    *,
    kind: str,
    require_anchor: bool = False,
) -> dict[str, Any] | None:
    """Select one original PDF page without trusting parsed cells or graph edges.

    The returned identity is only a retrieval locator.  It deliberately carries
    no generated description, table value, node bbox, or edge relation into the
    answering prompt; the vision model must re-read the original page.

    ``require_anchor`` is used only after prose RAG has missed.  It disables the
    single-page rescue that is useful for explicit "this table/flowchart"
    questions, so an unrelated question cannot trigger a visual model merely
    because the document happens to contain one table or figure.
    """
    explicit_pages = {
        int(match.group(1))
        for match in _PAGE_RE.finditer(str(question_text or ""))
        if int(match.group(1)) > 0
    }
    if kind == "table":
        tables = [item for item in ir.get("tables") or [] if isinstance(item, dict)]
        candidates: list[tuple[int, dict[str, Any]]] = []
        question = _normalize(question_text)
        for table in tables:
            page_no = int(table.get("page_no") or 0)
            if page_no <= 0 or (explicit_pages and page_no not in explicit_pages):
                continue
            match = _table_match(table, question)
            score = int(match["score"])
            caption = _caption_text(table)
            table_labels = re.findall(
                r"表\s*\d+(?:\s*[-－]\s*\d+)?",
                caption,
                flags=re.IGNORECASE,
            )
            if any(_mentioned(question, label) for label in table_labels):
                score += 20_000
            if page_no in explicit_pages:
                score += 100_000
            candidates.append((score, table))
        if not candidates:
            return None
        positive = [item for item in candidates if item[0] > 0]
        if require_anchor and not positive:
            return None
        ranked = positive or candidates
        unique_pages = {int(item[1].get("page_no") or 0) for item in ranked}
        ranked.sort(key=lambda item: (-item[0], str(item[1].get("table_id") or "")))
        top_score = ranked[0][0]
        top_pages = {
            int(item.get("page_no") or 0)
            for score, item in ranked
            if score == top_score
        }
        if len(top_pages) != 1 and len(unique_pages) != 1:
            return None
        selected = next(
            item for _score, item in ranked
            if int(item.get("page_no") or 0) in (top_pages if len(top_pages) == 1 else unique_pages)
        )
        return {
            "kind": "table",
            "page_no": int(selected.get("page_no") or 0),
            "source_unit_id": str(selected.get("table_id") or ""),
        }

    if kind == "flow":
        figures = [item for item in ir.get("figures") or [] if isinstance(item, dict)]
        nodes_by_figure: dict[str, list[dict[str, Any]]] = {}
        for node in ir.get("figure_nodes") or []:
            if isinstance(node, dict):
                nodes_by_figure.setdefault(str(node.get("figure_id") or ""), []).append(node)
        candidates = []
        for figure in figures:
            page_no = int(figure.get("page_no") or 0)
            if page_no <= 0 or (explicit_pages and page_no not in explicit_pages):
                continue
            figure_id = str(figure.get("figure_id") or "")
            score = _flow_figure_relevance(
                question_text,
                figure,
                nodes_by_figure.get(figure_id, []),
            )
            if page_no in explicit_pages:
                score += 100_000
            candidates.append((score, figure))
        if not candidates:
            return None
        unique_pages = {int(item[1].get("page_no") or 0) for item in candidates}
        candidates.sort(key=lambda item: (-item[0], str(item[1].get("figure_id") or "")))
        top_score = candidates[0][0]
        if require_anchor and not _flow_relevance_is_strong(top_score):
            return None
        top_pages = {
            int(item.get("page_no") or 0)
            for score, item in candidates
            if score == top_score
        }
        if len(top_pages) != 1 and len(unique_pages) != 1:
            return None
        selected = next(
            item for _score, item in candidates
            if int(item.get("page_no") or 0) in (top_pages if len(top_pages) == 1 else unique_pages)
        )
        return {
            "kind": "flow",
            "page_no": int(selected.get("page_no") or 0),
            "source_unit_id": str(selected.get("figure_id") or ""),
        }
    return None


def _graph_matches_accepted_review(
    figure: dict[str, Any],
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    review: dict[str, Any],
) -> bool:
    validation = validate_figure_graph(figure, nodes, edges)
    graph_hash = str(figure.get("graph_hash") or "")
    return (
        str(figure.get("graph_extraction_status") or "") in GRAPH_REVIEWABLE_STATUSES
        and bool(graph_hash)
        and bool(validation.get("valid"))
        and str(validation.get("graph_hash") or "") == graph_hash
        and str(review.get("decision") or "") == "accepted"
        and str(review.get("graph_hash") or "") == graph_hash
        and bool(str(review.get("reviewer_user_id") or ""))
    )


def _effective_graph_review(
    figure: dict[str, Any],
    persisted_review: dict[str, Any] | None,
    *,
    current_parse_run_id: str,
) -> dict[str, Any]:
    """Prefer the latest persisted decision; repaired IRs carry their own receipt.

    A manual graph repair creates a new immutable parse version.  There is no
    separate review row for that new parse, so its exact accepted receipt lives
    inside the IR.  If an administrator later records any decision for that
    parse, the persisted decision wins (including rejection).
    """
    if persisted_review:
        return persisted_review
    embedded = figure.get("structure_review")
    if not isinstance(embedded, dict):
        return {}
    figure_parse_run_id = str(figure.get("parse_run_id") or "").strip()
    embedded_parse_run_id = str(embedded.get("parse_run_id") or "").strip()
    expected_parse_run_id = str(current_parse_run_id or "").strip()
    if figure_parse_run_id or embedded_parse_run_id:
        if not expected_parse_run_id or not (
            figure_parse_run_id == embedded_parse_run_id == expected_parse_run_id
        ):
            return {}
    return dict(embedded)


def _limitation(code: str, message: str, *, kind: str) -> dict[str, Any]:
    return {
        "contract_version": STRUCTURAL_ANSWER_CONTRACT,
        "answer_status": "needs_clarification",
        "answerability": "needs_clarification",
        "answer_text": "",
        "answer_markdown": message,
        "evidence_tier": "none",
        "clarifying_question": message,
        "missing_information": code,
        "knowledge_citations": [],
        "raw_block_matches": [],
        "absence_proven": False,
        "answer_interpretation": "structural_evidence_required",
        "limitations": ["document_scope_only", code],
        "safe_actions": ["open_parsed_content", "clarify_question"],
        "retrieval_path": f"{kind}_structural_fail_closed",
        "retrieval_mode": "not_called",
        "reranker_applied": False,
    }


def build_structural_limitation(code: str, message: str, *, kind: str = "unknown") -> dict[str, Any]:
    return _limitation(code, message, kind=kind)


def _direct(
    answer_text: str,
    sources: list[dict[str, Any]],
    *,
    kind: str,
    absence_proven: bool = False,
    exhaustive_sources: list[dict[str, Any]] | None = None,
    exhaustive_predicate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    answer = {
        "contract_version": STRUCTURAL_ANSWER_CONTRACT,
        "answer_status": "answered",
        "answerability": "direct",
        "answer_text": answer_text,
        "answer_markdown": answer_text,
        "evidence_tier": "source_document",
        "clarifying_question": "",
        "missing_information": "",
        "knowledge_citations": [],
        "raw_block_matches": sources,
        "absence_proven": absence_proven,
        "answer_interpretation": "deterministic_structural_execution",
        "limitations": ["document_scope_only"],
        "safe_actions": ["open_parsed_content", "report_possible_omission"],
        "retrieval_path": f"{kind}_deterministic_adapter",
        "retrieval_mode": "not_called",
        "reranker_applied": False,
    }
    if exhaustive_sources is not None:
        answer["_structural_execution"] = {
            "mode": "exhaustive",
            "sources": [dict(item) for item in exhaustive_sources],
            "predicate": dict(exhaustive_predicate or {}),
        }
        answer["structural_execution"] = {
            "complete": True,
            "operation": str((exhaustive_predicate or {}).get("operation") or "structural_scan"),
            "traversed_unit_count": len(exhaustive_sources),
            "returned_unit_count": len(sources),
        }
    return answer


def _load_exact_ir(conn: Any, context: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    source_document_id = str(context.get("source_document_id") or "").strip()
    parse_run_id = str(context.get("parse_run_id") or "").strip()
    if not source_document_id or not parse_run_id:
        return None, _limitation(
            "structural_source_identity_missing",
            "当前会话没有绑定到同一活动解析版本，不能安全执行结构问答。",
            kind="unknown",
        )
    try:
        loaded = _load_document_ir_cached(conn, parse_run_id)
    except DocumentIrRepositoryError:
        return None, _limitation(
            "structural_source_unavailable",
            "当前活动解析产物不可读取，不能安全执行结构问答。",
            kind="unknown",
        )
    ir = loaded.get("document_ir") or {}
    if (
        str(loaded.get("source_document_id") or "") != source_document_id
        or str(ir.get("parse_run_id") or parse_run_id) != parse_run_id
    ):
        return None, _limitation(
            "structural_source_version_mismatch",
            "活动解析版本已经变化，不能使用旧结构证据回答。",
            kind="unknown",
        )
    return ir, None


def _load_active_structural_artifacts(
    conn: Any,
    context: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Load and verify the exact annotation/projection owned by active pointers."""
    source_document_id = str(context.get("source_document_id") or "").strip()
    parse_run_id = str(context.get("parse_run_id") or "").strip()
    if not source_document_id or not parse_run_id:
        return None, _limitation(
            "structural_source_identity_missing",
            "当前会话没有绑定到同一活动解析版本，不能安全执行结构问答。",
            kind="unknown",
        )
    try:
        row = fetch_one(
            conn,
            """SELECT d.doc_id AS source_document_id,
                      d.active_parse_run_id AS parse_run_id,
                      d.active_retrieval_projection_id AS projection_id,
                      a.document_ir_hash,
                      p.structure_annotation_id,
                      p.projection_hash,
                      p.artifact_path AS projection_artifact_path,
                      a.annotation_hash,
                      a.artifact_path AS annotation_artifact_path
                 FROM kb_documents d
                 JOIN document_retrieval_projections p
                   ON p.projection_id=d.active_retrieval_projection_id
                  AND p.source_document_id=d.doc_id
                  AND p.parse_run_id=d.active_parse_run_id
                  AND p.status='active'
                 JOIN document_structure_annotations a
                   ON a.annotation_id=p.structure_annotation_id
                  AND a.source_document_id=d.doc_id
                  AND a.parse_run_id=d.active_parse_run_id
                  AND a.status='verified'
                WHERE d.doc_id=%s AND d.active_parse_run_id=%s""",
            (source_document_id, parse_run_id),
        )
    except Exception:  # noqa: BLE001 - missing/unavailable active v3 schema fails closed
        row = None
    if not row:
        return None, _limitation(
            "structural_active_scope_unavailable",
            "当前文档没有可验证的活动结构投影，不能发布结构答案。",
            kind="unknown",
        )
    ir, ir_error = _load_exact_ir(
        conn,
        {"source_document_id": source_document_id, "parse_run_id": parse_run_id},
    )
    if ir_error is not None or ir is None:
        return None, ir_error
    try:
        annotation = load_structure_annotation(
            {
                "annotation_id": row.get("structure_annotation_id"),
                "annotation_hash": row.get("annotation_hash"),
                "artifact_path": row.get("annotation_artifact_path"),
            },
            document_ir=ir,
        )
        projection = load_retrieval_projection(
            {
                "projection_id": row.get("projection_id"),
                "projection_hash": row.get("projection_hash"),
                "artifact_path": row.get("projection_artifact_path"),
            },
            document_ir=ir,
            structure_annotation=annotation,
        )
        scope = canonical_structural_scope(
            {
                "source_document_id": row.get("source_document_id"),
                "parse_run_id": row.get("parse_run_id"),
                "document_ir_hash": row.get("document_ir_hash"),
                "structure_annotation_id": row.get("structure_annotation_id"),
                "annotation_hash": row.get("annotation_hash"),
                "projection_id": row.get("projection_id"),
            }
        )
    except (
        RetrievalProjectionRepositoryError,
        StructureAnnotationRepositoryError,
        StructuralReceiptError,
        ValueError,
    ):
        return None, _limitation(
            "structural_artifact_verification_failed",
            "当前活动结构产物未通过一致性校验，不能发布结构答案。",
            kind="unknown",
        )
    if (
        scope["source_document_id"] != source_document_id
        or scope["parse_run_id"] != parse_run_id
        or scope["document_ir_hash"] != str(ir.get("ir_hash") or "")
        or scope["structure_annotation_id"]
        != str(annotation.get("annotation_id") or "")
        or scope["annotation_hash"] != str(annotation.get("annotation_hash") or "")
        or scope["projection_id"] != str(projection.get("projection_id") or "")
    ):
        return None, _limitation(
            "structural_active_scope_mismatch",
            "活动结构版本在读取时发生变化，不能使用旧结构证据回答。",
            kind="unknown",
        )
    return {
        "document_ir": ir,
        "structure_annotation": annotation,
        "retrieval_projection": projection,
        "exact_document_scope": scope,
    }, None


def _load_document_ir_cached(conn: Any, parse_run_id: str) -> dict[str, Any]:
    """Cache one verified immutable IR while still detecting artifact changes."""
    with _IR_CACHE_LOCK:
        cached = _IR_CACHE.get(parse_run_id)
    if cached is not None:
        signature, loaded = cached
        try:
            stat = Path(signature[0]).stat()
            current = (signature[0], int(stat.st_mtime_ns), int(stat.st_size))
        except OSError:
            current = ("", -1, -1)
        if current == signature:
            with _IR_CACHE_LOCK:
                _IR_CACHE.move_to_end(parse_run_id)
            return loaded
        with _IR_CACHE_LOCK:
            _IR_CACHE.pop(parse_run_id, None)

    loaded = load_document_ir(conn, parse_run_id)
    files = ((loaded.get("artifact_paths") or {}).get("files") or {})
    document_ir_path = str(files.get("document_ir.json") or "")
    if document_ir_path:
        try:
            stat = Path(document_ir_path).stat()
        except OSError:
            return loaded
        signature = (document_ir_path, int(stat.st_mtime_ns), int(stat.st_size))
        with _IR_CACHE_LOCK:
            _IR_CACHE[parse_run_id] = (signature, loaded)
            _IR_CACHE.move_to_end(parse_run_id)
            while len(_IR_CACHE) > _IR_CACHE_MAXSIZE:
                _IR_CACHE.popitem(last=False)
    return loaded


def _caption_text(table: dict[str, Any]) -> str:
    return "；".join(str(value).strip() for value in table.get("caption") or [] if str(value).strip())


def _caption_number_qualifiers(table: dict[str, Any]) -> list[str]:
    caption = _caption_text(table)
    values: list[str] = []
    for match in re.finditer(
        r"(?:表|Tab)\s*(\d+(?:\s*[-－]\s*\d+)?)",
        caption,
        flags=re.IGNORECASE,
    ):
        number = re.sub(r"\s+", "", match.group(1)).replace("－", "-")
        values.extend((match.group(0), f"表{number}", f"Tab {number}"))
    return list(dict.fromkeys(values))


def _caption_qualifiers(table: dict[str, Any]) -> list[str]:
    caption = _caption_text(table)
    values = _caption_number_qualifiers(table)
    reduced = re.sub(
        r"(?:表|Tab)\s*\d+(?:\s*[-－]\s*\d+)?",
        " ",
        caption,
        flags=re.IGNORECASE,
    )
    for phrase in _CAPTION_STOP_PHRASES:
        reduced = reduced.replace(phrase, " ")
    values.extend(re.findall(r"[A-Za-z0-9.]+|[\u4e00-\u9fff]{2,8}", reduced))
    return [value for value in dict.fromkeys(values) if len(_normalize(value)) >= 2]


def _query_table_roles(question_text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", str(question_text or ""))
    return {
        role
        for role, pattern in _TABLE_QUERY_ROLE_PATTERNS.items()
        if pattern.search(normalized)
    }


def _table_roles(table: dict[str, Any]) -> set[str]:
    normalized = unicodedata.normalize("NFKC", _caption_text(table))
    return {
        role
        for role, pattern in _TABLE_ROLE_PATTERNS.items()
        if pattern.search(normalized)
    }


def _query_dosage_forms(question_text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", str(question_text or ""))
    return {
        form
        for form, pattern in _DOSAGE_FORM_PATTERNS.items()
        if pattern.search(normalized)
    }


def _table_dosage_forms(table: dict[str, Any]) -> set[str]:
    caption = unicodedata.normalize("NFKC", _caption_text(table))
    return {
        form
        for form, pattern in _DOSAGE_FORM_PATTERNS.items()
        if pattern.search(caption)
    }


def _display_table_label(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"\$?\^\s*\{?\s*[A-Za-z0-9]+\s*\}?\$?", "", text)
    return re.sub(r"\s+", " ", text.replace("$", "")).strip()


def _table_group_caption(table: dict[str, Any]) -> str:
    caption = _caption_text(table) or str(table.get("table_id") or "表格")
    normalized = _normalize(caption)
    if "口服" in caption or "oral" in normalized:
        return f"口服制剂（{caption}）"
    if "注射" in caption or "injection" in normalized:
        return f"注射制剂（{caption}）"
    return caption


def _column_mentioned(question: str, value: Any) -> bool:
    display = _display_table_label(value)
    if _mentioned(question, value) or _mentioned(question, display):
        return True
    return False


def _marker_polarity(value: Any) -> bool | None:
    """Return explicit positive/negative marker semantics, else unknown.

    Row-to-column enumeration is only complete when every traversed source cell
    has known polarity.  Arbitrary non-empty text must never be silently treated
    as a positive clinical indication.
    """
    # Real MinerU tables commonly preserve LaTeX math delimiters and append a
    # footnote marker to the polarity sign (for example ``$+^b$``).  Footnote
    # binding still uses the raw value; only the polarity classifier consumes
    # the display-normalized sign.
    text = _display_table_label(value)
    if _POSITIVE_MARKER_RE.fullmatch(text):
        return True
    if _NEGATIVE_MARKER_RE.fullmatch(text):
        return False
    return None


def _matched_row_coordinates(
    question: str,
    row_labels: dict[int, dict[str, Any]],
) -> list[int]:
    """Match all independently named rows while removing nested aliases.

    Chinese drug names commonly nest (``奥美拉唑`` is a suffix of
    ``艾司奥美拉唑``).  When both labels match the same query span, only the
    longest exact label is the intended row.  Distinct non-nested rows remain
    available for genuine multi-row questions.
    """
    matched = [
        (row, _normalize(slot.get("text")))
        for row, slot in row_labels.items()
        if _mentioned(question, slot.get("text"))
    ]
    spans_by_label: dict[str, list[tuple[int, int]]] = {}
    for _row, label in matched:
        spans_by_label[label] = [
            (match.start(), match.end())
            for match in re.finditer(re.escape(label), question)
        ]

    def only_nested_occurrences(label: str) -> bool:
        spans = spans_by_label.get(label) or []
        if not spans:
            return False
        longer_spans = [
            span
            for other_label, other_spans in spans_by_label.items()
            if label != other_label and label and label in other_label
            for span in other_spans
        ]
        return bool(longer_spans) and all(
            any(other_start <= start and end <= other_end for other_start, other_end in longer_spans)
            for start, end in spans
        )

    return [row for row, label in matched if not only_nested_occurrences(label)]


def _resolved_slot(table: dict[str, Any], slot: dict[str, Any]) -> dict[str, Any]:
    """Dereference one merged coordinate without losing its selected slot ID."""
    if str(slot.get("cell_value_state") or "") != CELL_MERGED_INHERITED:
        return dict(slot)
    origin_cell_id = str(slot.get("origin_cell_id") or "")
    origin = next(
        (
            candidate
            for candidate in table.get("slot_map") or []
            if isinstance(candidate, dict)
            and str(candidate.get("origin_cell_id") or "") == origin_cell_id
            and str(candidate.get("slot_kind") or "") == "origin"
        ),
        None,
    )
    resolved = dict(slot)
    resolved["matrix_slot_state"] = CELL_MERGED_INHERITED
    if not origin or str(origin.get("cell_value_state") or "") not in {CELL_SOURCE_VALUE, CELL_SOURCE_BLANK}:
        resolved.update({"cell_value_state": CELL_PARSE_UNKNOWN, "text": ""})
        return resolved
    resolved.update(
        {
            "cell_value_state": origin.get("cell_value_state"),
            "text": str(origin.get("text") or ""),
            "inherited_from_slot_id": origin.get("slot_id"),
        }
    )
    return resolved


def _table_axes(table: dict[str, Any]) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    slots = [slot for slot in table.get("slot_map") or [] if isinstance(slot, dict)]
    header_rows = {
        int(value) for value in table.get("header_rows_json") or []
        if isinstance(value, int) and not isinstance(value, bool) and value > 0
    } or {1}
    row_labels: dict[int, dict[str, Any]] = {}
    column_labels: dict[int, dict[str, Any]] = {}
    for raw_slot in slots:
        slot = _resolved_slot(table, raw_slot)
        row = int(slot.get("row_index") or 0)
        column = int(slot.get("column_index") or 0)
        if not row or not column or not str(slot.get("text") or "").strip():
            continue
        # This adapter defines row identities from column 1, so the top-left
        # header is the row-axis name (for example ``drug\\indication``), not a
        # queryable data column.  Treating it as both axes produces tautologies
        # such as ``primary x metabolic pathway = primary``.
        if row in header_rows and column > 1:
            previous = column_labels.get(column)
            if previous:
                previous["text"] = f"{previous['text']} / {slot['text']}"
            else:
                column_labels[column] = dict(slot)
        elif row not in header_rows and column == 1:
            row_labels[row] = dict(slot)
    return row_labels, column_labels


def _slot_by_coordinate(table: dict[str, Any]) -> dict[tuple[int, int], dict[str, Any]]:
    return {
        (int(slot.get("row_index") or 0), int(slot.get("column_index") or 0)): slot
        for slot in table.get("slot_map") or []
        if isinstance(slot, dict) and int(slot.get("row_index") or 0) > 0 and int(slot.get("column_index") or 0) > 0
    }


def _footnote_markers(value: Any) -> list[str]:
    """Return ordered unique source markers without interpreting typography."""
    text = str(value or "")
    return list(dict.fromkeys([
        *_FOOTNOTE_MARKER_RE.findall(text),
        *(match.group(1).casefold() for match in _FOOTNOTE_ALPHA_RE.finditer(text)),
    ]))


def _footnote_entries(table: dict[str, Any]) -> dict[str, list[str]]:
    """Map conventional table-note markers to their source explanations."""
    entries: dict[str, list[str]] = {}

    def add_first(marker: str, explanation: str) -> None:
        # Bilingual tables often repeat the same superscript before the
        # translated note.  The first occurrence is the source-language note;
        # publishing both creates a duplicate and can leave dangling brackets.
        bucket = entries.setdefault(marker, [])
        if explanation and not bucket:
            bucket.append(explanation)

    for raw_note in table.get("footnote") or []:
        note = str(raw_note or "").strip()
        if not note:
            continue
        matches = list(_FOOTNOTE_MARKER_RE.finditer(note))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(note)
            explanation = note[match.end():end]
            explanation = re.split(r"[;；\n]", explanation, maxsplit=1)[0]
            explanation = re.sub(r"^[\s:：、,，.．^{}$+-]+", "", explanation).strip()
            explanation = explanation.rstrip(" ，,。.；;（(")
            if explanation:
                add_first(match.group(0), explanation)
        alpha_matches = list(_FOOTNOTE_ALPHA_RE.finditer(note))
        for index, match in enumerate(alpha_matches):
            end = alpha_matches[index + 1].start() if index + 1 < len(alpha_matches) else len(note)
            explanation = note[match.end():end]
            explanation = re.split(r"[;；\n]", explanation, maxsplit=1)[0]
            explanation = re.sub(r"^[\s:：、,，.．^{}$+-]+", "", explanation).strip()
            explanation = explanation.rstrip(" ，,。.；;（(")
            if explanation:
                add_first(match.group(1).casefold(), explanation)
        for match in _FOOTNOTE_BARE_ALPHA_RE.finditer(note):
            explanation = note[match.end():]
            explanation = re.split(r"[;；\n]", explanation, maxsplit=1)[0]
            explanation = explanation.rstrip(" ，,。.；;（(").strip()
            if explanation:
                add_first(match.group(1).casefold(), explanation)
    return entries


def _resolved_footnote_explanations(
    table: dict[str, Any],
    *,
    cell_value: Any,
    question_text: str,
) -> list[tuple[str, str]]:
    if not _FOOTNOTE_QUERY_RE.search(question_text):
        return []
    markers = _footnote_markers(cell_value)
    explicit_markers = _footnote_markers(question_text)
    if explicit_markers:
        markers = [marker for marker in markers if marker in explicit_markers]
    entries = _footnote_entries(table)
    return [
        (marker, explanation)
        for marker in markers
        for explanation in entries.get(marker) or []
    ]


def _footnote_explanations_for_values(
    table: dict[str, Any],
    *values: Any,
) -> list[tuple[str, str]]:
    markers = list(dict.fromkeys(
        marker
        for value in values
        for marker in _footnote_markers(value)
    ))
    entries = _footnote_entries(table)
    return [
        (marker, explanation)
        for marker in markers
        for explanation in entries.get(marker) or []
    ]


def _positive_rows_for_column(
    *,
    ir: dict[str, Any],
    table: dict[str, Any],
    row_labels: dict[int, dict[str, Any]],
    column_labels: dict[int, dict[str, Any]],
    slots: dict[tuple[int, int], dict[str, Any]],
    column: int,
    positive_markers_only: bool = False,
) -> tuple[dict[str, tuple[str, dict[str, Any]]], list[dict[str, Any]], dict[str, Any] | None]:
    positive: dict[str, tuple[str, dict[str, Any]]] = {}
    exhaustive_sources: list[dict[str, Any]] = []
    column_label = str(column_labels[column].get("text") or "")
    for row, row_slot in sorted(row_labels.items()):
        slot = slots.get((row, column))
        if not slot:
            return {}, [], _limitation("table_matrix_drift", "表格槽位在读取时不完整，不能回答。", kind="table")
        slot = _resolved_slot(table, slot)
        state = str(slot.get("cell_value_state") or CELL_PARSE_UNKNOWN)
        if state == CELL_PARSE_UNKNOWN:
            return {}, [], _limitation("table_cell_unknown", "相关单元格解析状态未知，不能把它当作空白或否定。", kind="table")
        row_label = str(row_slot.get("text") or "")
        source = _table_source(
            ir=ir,
            table=table,
            row_label=row_label,
            column_label=column_label,
            slot=slot,
            claim_kind="table_blank" if state == CELL_SOURCE_BLANK else "table_comparison",
        )
        exhaustive_sources.append(source)
        value = str(slot.get("text") or "").strip()
        if state in {CELL_SOURCE_VALUE, CELL_MERGED_INHERITED} and value:
            if positive_markers_only:
                polarity = _marker_polarity(value)
                if polarity is None:
                    return {}, [], _limitation(
                        "table_marker_semantics_unknown",
                        f"{_caption_text(table) or '相关表格'}中“{row_label} × {column_label}”的标记“{value}”无法安全解释为肯定或否定，请先复核表格。",
                        kind="table",
                    )
                if not polarity:
                    continue
            normalized = _normalize(row_label)
            if normalized:
                positive[normalized] = (row_label, source)
    return positive, exhaustive_sources, None


def _table_match(
    table: dict[str, Any],
    question: str,
    *,
    query_roles: set[str] | None = None,
    query_dosage_forms: set[str] | None = None,
) -> dict[str, Any]:
    row_labels, column_labels = _table_axes(table)
    rows = _matched_row_coordinates(question, row_labels)
    columns = [column for column, slot in column_labels.items() if _column_mentioned(question, slot.get("text"))]
    qualifiers = [value for value in _caption_qualifiers(table) if _mentioned(question, value)]
    number_qualifiers = [value for value in _caption_number_qualifiers(table) if _mentioned(question, value)]
    requested_roles = set(query_roles or ())
    role_matches = sorted(requested_roles.intersection(_table_roles(table)))
    requested_forms = set(query_dosage_forms or ())
    dosage_form_matches = sorted(requested_forms.intersection(_table_dosage_forms(table)))
    score = (
        len(rows) * 4
        + len(columns) * 4
        + len(qualifiers) * 6
        + len(role_matches) * 12
        + len(dosage_form_matches) * 20
    )
    return {
        "table": table,
        "row_labels": row_labels,
        "column_labels": column_labels,
        "rows": rows,
        "columns": columns,
        "qualifiers": qualifiers,
        "number_qualifiers": number_qualifiers,
        "role_matches": role_matches,
        "dosage_form_matches": dosage_form_matches,
        "score": score,
    }


def _remove_nested_column_alias_matches(
    matches: list[dict[str, Any]],
    question: str,
) -> None:
    """Prefer an explicitly named longer column over its nested alias.

    For example, a question naming ``GERD 症状控制`` must not also execute a
    different table's generic ``GERD`` column.  Equal labels in multiple
    dosage-form tables remain valid and are not deduplicated.
    """
    candidates: list[tuple[dict[str, Any], int, str]] = []
    for table_match in matches:
        for column in table_match["columns"]:
            label = _normalize(_display_table_label(table_match["column_labels"][column].get("text")))
            if label:
                candidates.append((table_match, column, label))
    spans_by_label = {
        label: [(item.start(), item.end()) for item in re.finditer(re.escape(label), question)]
        for _table_match, _column, label in candidates
    }

    def only_nested(label: str) -> bool:
        spans = spans_by_label.get(label) or []
        if not spans:
            return False
        longer_spans = [
            span
            for other_label, other_spans in spans_by_label.items()
            if label != other_label and label in other_label
            for span in other_spans
        ]
        return bool(longer_spans) and all(
            any(other_start <= start and end <= other_end for other_start, other_end in longer_spans)
            for start, end in spans
        )

    for table_match in matches:
        original_count = len(table_match["columns"])
        table_match["columns"] = [
            column
            for column in table_match["columns"]
            if not only_nested(
                _normalize(_display_table_label(table_match["column_labels"][column].get("text")))
            )
        ]
        table_match["score"] -= (original_count - len(table_match["columns"])) * 4


def _positive_columns_for_row(
    *,
    ir: dict[str, Any],
    table: dict[str, Any],
    row_labels: dict[int, dict[str, Any]],
    column_labels: dict[int, dict[str, Any]],
    slots: dict[tuple[int, int], dict[str, Any]],
    row: int,
) -> tuple[list[tuple[str, str, dict[str, Any]]], list[dict[str, Any]], dict[str, Any] | None]:
    row_label = str(row_labels[row].get("text") or "")
    positive: list[tuple[str, str, dict[str, Any]]] = []
    exhaustive_sources: list[dict[str, Any]] = []
    for column, column_slot in sorted(column_labels.items()):
        slot = slots.get((row, column))
        if not slot:
            return [], [], _limitation("table_matrix_drift", "表格槽位在读取时不完整，不能回答。", kind="table")
        slot = _resolved_slot(table, slot)
        state = str(slot.get("cell_value_state") or CELL_PARSE_UNKNOWN)
        if state == CELL_PARSE_UNKNOWN:
            return [], [], _limitation("table_cell_unknown", "相关单元格解析状态未知，不能把它当作空白或否定。", kind="table")
        column_label = str(column_slot.get("text") or "")
        source = _table_source(
            ir=ir,
            table=table,
            row_label=row_label,
            column_label=column_label,
            slot=slot,
            claim_kind="table_blank" if state == CELL_SOURCE_BLANK else "table_marker",
        )
        exhaustive_sources.append(source)
        if state == CELL_SOURCE_BLANK:
            continue
        marker = str(slot.get("text") or "").strip()
        polarity = _marker_polarity(marker)
        if polarity is None:
            return [], [], _limitation(
                "table_marker_semantics_unknown",
                f"{_caption_text(table) or '相关表格'}中“{row_label} × {column_label}”的标记“{marker}”无法安全解释为肯定或否定，请先复核表格。",
                kind="table",
            )
        if polarity:
            positive.append((column_label, marker, source))
    return positive, exhaustive_sources, None


def _table_source(
    *,
    ir: dict[str, Any],
    table: dict[str, Any],
    row_label: str,
    column_label: str,
    slot: dict[str, Any],
    claim_kind: str,
) -> dict[str, Any]:
    state = str(slot.get("cell_value_state") or CELL_PARSE_UNKNOWN)
    value = str(slot.get("text") or "")
    shown_value = value if state == CELL_SOURCE_VALUE else "[源表为空/未标示]"
    caption = _caption_text(table)
    footnote = "；".join(str(item).strip() for item in table.get("footnote") or [] if str(item).strip())
    source_text = f"表题：{caption}\n行：{row_label}\n列：{column_label}\n单元格：{shown_value}"
    if footnote:
        source_text += f"\n表注：{footnote}"
    identity = {
        "source_document_id": ir.get("source_id"),
        "parse_run_id": ir.get("parse_run_id"),
        "document_ir_hash": ir.get("ir_hash"),
        "unit_kind": "table_slot",
        "table_id": table.get("table_id"),
        "slot_id": slot.get("slot_id"),
        "origin_cell_id": slot.get("origin_cell_id"),
        "slot_map_hash": table.get("slot_map_hash"),
    }
    return {
        "source_key": _source_key(identity),
        **identity,
        "claim_kind": claim_kind,
        "source_bucket": "document_structure",
        "source_role": "table_matrix",
        "page_no": table.get("page_no"),
        "bbox": table.get("bbox"),
        "paragraph_id": f"table:{table.get('table_id')}:slot:{slot.get('slot_id')}",
        "locator": f"table:{table.get('table_id')}:slot:{slot.get('slot_id')}",
        "quote_text": source_text,
        "matched_excerpt": source_text,
        "raw_text_hash": _raw_hash(source_text),
        "cell_value_state": state,
        "matrix_slot_state": slot.get("matrix_slot_state") or slot.get("cell_value_state"),
        "inherited_from_slot_id": slot.get("inherited_from_slot_id"),
    }


def _answer_table(ir: dict[str, Any], question_text: str) -> dict[str, Any] | None:
    question = _normalize(question_text)
    tables = [table for table in ir.get("tables") or [] if isinstance(table, dict)]
    if not tables:
        return None
    query_roles = _query_table_roles(question_text)
    query_dosage_forms = _query_dosage_forms(question_text)
    matches = [
        _table_match(
            table,
            question,
            query_roles=query_roles,
            query_dosage_forms=query_dosage_forms,
        )
        for table in tables
    ]
    # Natural scalar questions such as “奥美拉唑可以用于酸性消化不良吗” do
    # not say “适应证”, but an exact indication-column match provides the
    # missing semantic role.  Infer the role only from a matched column in an
    # indication table, never from the generic word “用于” alone.
    if (
        not query_roles
        and _NATURAL_INDICATION_USE_RE.search(question_text)
        and any(
            match["columns"] and "indications" in _table_roles(match["table"])
            for match in matches
        )
    ):
        query_roles = {"indications"}
        matches = [
            _table_match(
                table,
                question,
                query_roles=query_roles,
                query_dosage_forms=query_dosage_forms,
            )
            for table in tables
        ]
    _remove_nested_column_alias_matches(matches, question)
    explicit = bool(_TABLE_EXPLICIT_RE.search(question_text))
    reverse_query = bool(_REVERSE_RE.search(question_text))
    has_named_column = any(
        match["columns"]
        and (not query_roles or match["role_matches"])
        and (not query_dosage_forms or match["dosage_form_matches"])
        for match in matches
    )
    implicit = any(match["rows"] and match["columns"] for match in matches) or any(
        reverse_query and match["columns"] and match["role_matches"]
        for match in matches
    )
    row_enumeration = bool(
        query_roles
        and not has_named_column
        and _ROW_POSITIVE_COLUMN_RE.search(question_text)
        and any(match["rows"] and match["role_matches"] for match in matches)
    )
    implicit = implicit or row_enumeration
    if not explicit and not implicit:
        return None
    relevant = [match for match in matches if match["score"] > 0]
    if _TABLE_NUMBER_QUERY_RE.search(question_text):
        number_qualifier_relevant = [match for match in relevant if match["number_qualifiers"]]
        if number_qualifier_relevant:
            relevant = number_qualifier_relevant
    if query_roles:
        role_relevant = [match for match in relevant if match["role_matches"]]
        if role_relevant:
            relevant = role_relevant
    if query_dosage_forms:
        form_relevant = [match for match in relevant if match["dosage_form_matches"]]
        if form_relevant:
            relevant = form_relevant
    if has_named_column:
        # A named column is a scalar/coordinate query.  Tables that only match
        # the row must not degrade into “enumerate the whole row”, otherwise a
        # blank in one table can be polluted by unrelated columns in another.
        column_relevant = [match for match in relevant if match["columns"]]
        if column_relevant:
            relevant = column_relevant
    role_enumeration = bool(row_enumeration or (reverse_query and query_roles))
    if row_enumeration:
        relevant = [match for match in relevant if match["rows"] and match["role_matches"]]
    if not relevant:
        return _limitation(
            "table_target_ambiguous",
            "问题依赖表格，但尚不能唯一定位到具体表、行和列；请补充表号、药物或列名。",
            kind="table",
        )
    trusted = [match for match in relevant if str(match["table"].get("matrix_status") or "") == TABLE_MATRIX_SAFE]
    untrusted = [match for match in relevant if str(match["table"].get("matrix_status") or "") != TABLE_MATRIX_SAFE]
    if not trusted:
        captions = "、".join(
            dict.fromkeys(
                _caption_text(item["table"]) or str(item["table"].get("table_id") or "相关表格")
                for item in untrusted or relevant
            )
        )
        return _limitation(
            "table_structure_untrusted",
            f"已定位到{captions}，但表格尚未通过完整矩阵校验；请先复核行列、正负标记及表注，本次不把普通行文本改写成表格结论。",
            kind="table",
        )

    comparison = bool(_COMPARE_RE.search(question_text))
    trusted.sort(key=lambda item: (-int(item["score"]), str(item["table"].get("table_id") or "")))
    top_score = int(trusted[0]["score"])
    selected = [item for item in trusted if int(item["score"]) == top_score]
    if row_enumeration:
        selected = [item for item in trusted if item["rows"] and item["role_matches"]]
    elif reverse_query and query_roles:
        selected = [item for item in trusted if item["columns"] and item["role_matches"]]
    elif comparison:
        selected = [item for item in trusted if item["rows"] and item["columns"] and (item["qualifiers"] or len(trusted) == 1)] or selected
    elif len(selected) > 1:
        captions = "、".join(_caption_text(item["table"]) or str(item["table"].get("table_id")) for item in selected)
        return _limitation(
            "table_target_ambiguous",
            f"同一问题可对应多张表（{captions}）；请明确表号或剂型。",
            kind="table",
        )
    else:
        selected = selected[:1]

    answers: list[str] = []
    sources: list[dict[str, Any]] = []
    traversed_sources: list[dict[str, Any]] = []
    reverse = reverse_query
    intersection = reverse and bool(_INTERSECTION_RE.search(question_text))

    if intersection:
        criteria: list[dict[str, Any]] = []
        exhaustive_sources: list[dict[str, Any]] = []
        for match in selected:
            if match["rows"] or not match["columns"]:
                continue
            table = match["table"]
            row_labels = match["row_labels"]
            column_labels = match["column_labels"]
            slots = _slot_by_coordinate(table)
            caption = _caption_text(table) or str(table.get("table_id") or "表格")
            for column in match["columns"]:
                positive, criterion_sources, error = _positive_rows_for_column(
                    ir=ir,
                    table=table,
                    row_labels=row_labels,
                    column_labels=column_labels,
                    slots=slots,
                    column=column,
                    positive_markers_only="indications" in _table_roles(table),
                )
                if error is not None:
                    return error
                exhaustive_sources.extend(criterion_sources)
                criteria.append({
                    "caption": caption,
                    "column_label": str(column_labels[column].get("text") or ""),
                    "positive": positive,
                })
        if len(criteria) >= 2:
            common_keys = set(criteria[0]["positive"])
            for criterion in criteria[1:]:
                common_keys.intersection_update(criterion["positive"])
            ordered_keys = [key for key in criteria[0]["positive"] if key in common_keys]
            common_labels = [criteria[0]["positive"][key][0] for key in ordered_keys]
            common_sources = [
                criterion["positive"][key][1]
                for key in ordered_keys
                for criterion in criteria
            ]
            captions = list(dict.fromkeys(str(criterion["caption"]) for criterion in criteria))
            if len(captions) == 1:
                columns = "、".join(str(criterion["column_label"]) for criterion in criteria)
                answer_text = (
                    f"{captions[0]}中，同时在{columns}列有明确标示的项目："
                    f"{'、'.join(common_labels) if common_labels else '没有'}。"
                )
            else:
                labels = "；".join(
                    f"{criterion['caption']}的{criterion['column_label']}列"
                    for criterion in criteria
                )
                answer_text = (
                    f"同时满足{labels}的项目："
                    f"{'、'.join(common_labels) if common_labels else '没有'}。"
                )
            return _direct(
                answer_text,
                common_sources or exhaustive_sources,
                kind="table",
                absence_proven=not bool(common_labels),
                exhaustive_sources=exhaustive_sources,
                exhaustive_predicate={"operation": "table_column_intersection"},
            )

    for match in selected:
        table = match["table"]
        row_labels = match["row_labels"]
        column_labels = match["column_labels"]
        slots = _slot_by_coordinate(table)
        caption = _caption_text(table) or str(table.get("table_id") or "表格")
        row_coordinates = list(match["rows"])
        column_coordinates = list(match["columns"])

        if row_enumeration and row_coordinates and not column_coordinates:
            for row in row_coordinates:
                positive, row_sources, error = _positive_columns_for_row(
                    ir=ir,
                    table=table,
                    row_labels=row_labels,
                    column_labels=column_labels,
                    slots=slots,
                    row=row,
                )
                if error is not None:
                    return error
                row_label = str(row_labels[row].get("text") or "")
                labels: list[str] = []
                table_notes: list[tuple[str, str]] = []
                for label, marker, _source in positive:
                    display_label = _display_table_label(label)
                    rendered = (
                        display_label
                        if marker in {"+", "＋", "√", "✓", "✔", "是", "有", "适用", "推荐"}
                        else f"{display_label}（源表标记：{marker}）"
                    )
                    explanations = _footnote_explanations_for_values(table, label, marker)
                    table_notes.extend(explanations)
                    labels.append(rendered)
                statement = (
                    f"{_table_group_caption(table)}中，{row_label}明确标示的适应证："
                    f"{'、'.join(labels) if labels else '没有阳性标记'}。"
                )
                unique_notes = list(dict.fromkeys(table_notes))
                if unique_notes:
                    statement += " 相关备注：" + "；".join(
                        f"{note_marker}：{explanation}"
                        for note_marker, explanation in unique_notes
                    ) + "。"
                answers.append(statement)
                sources.extend(source for _label, _marker, source in positive)
                traversed_sources.extend(row_sources)
            continue

        if reverse and column_coordinates and not row_coordinates:
            for column in column_coordinates:
                column_label = str(column_labels[column].get("text") or "")
                positive, criterion_sources, error = _positive_rows_for_column(
                    ir=ir,
                    table=table,
                    row_labels=row_labels,
                    column_labels=column_labels,
                    slots=slots,
                    column=column,
                    positive_markers_only="indications" in _table_roles(table),
                )
                if error is not None:
                    return error
                positive_labels = [item[0] for item in positive.values()]
                sources.extend(item[1] for item in positive.values())
                traversed_sources.extend(criterion_sources)
                statement = (
                    f"{_table_group_caption(table)}中，{_display_table_label(column_label)}列有明确标示的项目："
                    f"{'、'.join(positive_labels) if positive_labels else '没有阳性标记'}。"
                )
                notes = list(dict.fromkeys(_footnote_explanations_for_values(table, column_label)))
                if notes:
                    statement += " 相关备注：" + "；".join(
                        f"{marker}：{explanation}" for marker, explanation in notes
                    ) + "。"
                answers.append(statement)
            continue

        if not row_coordinates or not column_coordinates:
            return _limitation(
                "table_coordinate_ambiguous",
                "已定位到相关表格，但还缺少可唯一确定的行或列；请补充药物、项目或列名。",
                kind="table",
            )
        for row in row_coordinates:
            for column in column_coordinates:
                slot = slots.get((row, column))
                if not slot:
                    return _limitation("table_matrix_drift", "表格槽位在读取时不完整，不能回答。", kind="table")
                slot = _resolved_slot(table, slot)
                state = str(slot.get("cell_value_state") or CELL_PARSE_UNKNOWN)
                if state == CELL_PARSE_UNKNOWN:
                    return _limitation("table_cell_unknown", "相关单元格解析状态未知，不能把它当作空白或否定。", kind="table")
                row_label = str(row_labels[row].get("text") or "")
                column_label = str(column_labels[column].get("text") or "")
                if state == CELL_SOURCE_BLANK:
                    statement = f"{caption}：{row_label} × {column_label} 的源表单元格为空/未标示；这不等于禁忌或不适用。"
                    claim_kind = "table_blank"
                else:
                    footnote_explanations = _resolved_footnote_explanations(
                        table,
                        cell_value=slot.get("text"),
                        question_text=question_text,
                    )
                    if not footnote_explanations and _FOOTNOTE_QUERY_RE.search(question_text):
                        footnote_explanations = _footnote_explanations_for_values(
                            table,
                            column_label,
                            slot.get("text"),
                        )
                    if footnote_explanations:
                        explanation = "；".join(
                            f"标记“{marker}”表示：{text}"
                            for marker, text in footnote_explanations
                        )
                        statement = f"{caption}：{row_label} × {column_label} 中的{explanation}。"
                        claim_kind = "table_footnote"
                    else:
                        statement = f"{caption}：{row_label} × {column_label} = {str(slot.get('text') or '')}。"
                        claim_kind = "table_value"
                answers.append(statement)
                sources.append(
                    _table_source(
                        ir=ir,
                        table=table,
                        row_label=row_label,
                        column_label=column_label,
                        slot=slot,
                        claim_kind=claim_kind,
                    )
                )
    if not answers or (not sources and not traversed_sources):
        return _limitation("table_evidence_missing", "没有形成可核验的表格槽位证据。", kind="table")
    answer = _direct(
        "\n".join(answers),
        sources or traversed_sources,
        kind="table",
        absence_proven=bool((reverse or row_enumeration) and not sources),
        exhaustive_sources=traversed_sources if reverse or row_enumeration else None,
        exhaustive_predicate=(
            {"operation": "table_row_positive_column_scan", "semantic_roles": sorted(query_roles)}
            if row_enumeration
            else {"operation": "table_column_scan"}
            if reverse
            else None
        ),
    )
    if (reverse or row_enumeration) and isinstance(answer.get("structural_execution"), dict):
        answer["structural_execution"] = {
            **answer["structural_execution"],
            "returned_unit_count": len(sources),
        }
    if role_enumeration and untrusted:
        untrusted_captions = "、".join(
            dict.fromkeys(
                _caption_text(item["table"]) or str(item["table"].get("table_id") or "相关表格")
                for item in untrusted
            )
        )
        gap = f"以下相关表格尚未通过完整矩阵校验，未纳入上述结果：{untrusted_captions}。"
        answer.update({
            "answer_status": "partial",
            "answerability": "partial",
            "answer_markdown": f"{answer['answer_text']}\n\n{gap}",
            "clarifying_question": gap,
            "missing_information": "table_structure_partially_untrusted",
            "limitations": list(dict.fromkeys([
                *(answer.get("limitations") or []),
                "table_structure_partially_untrusted",
            ])),
            "safe_actions": list(dict.fromkeys([
                *(answer.get("safe_actions") or []),
                "review_document_structure",
            ])),
        })
        if isinstance(answer.get("structural_execution"), dict):
            answer["structural_execution"] = {
                **answer["structural_execution"],
                "complete": False,
                "gap_reason": "table_structure_partially_untrusted",
            }
    return answer


def _latest_graph_reviews(
    conn: Any,
    parse_run_id: str,
    figure_ids: list[str],
) -> dict[str, dict[str, Any]] | None:
    if not figure_ids:
        return {}
    try:
        rows = fetch_all(
            conn,
            """SELECT review_id,figure_id,graph_hash,decision,reviewer_user_id,reviewed_at
                 FROM document_figure_structure_reviews
                WHERE parse_run_id=%s AND figure_id = ANY(%s)
                ORDER BY reviewed_at DESC,review_id DESC""",
            (parse_run_id, figure_ids),
        )
    except Exception:  # noqa: BLE001 - unavailable review state is distinct from no rows
        return None
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        figure_id = str(row.get("figure_id") or "")
        if figure_id and figure_id not in latest:
            latest[figure_id] = dict(row)
    return latest


def _find_paths(adjacency: dict[str, list[tuple[str, dict[str, Any]]]], start: str, end: str, limit: int = 5) -> list[list[dict[str, Any]]]:
    paths: list[list[dict[str, Any]]] = []
    queue: deque[tuple[str, list[dict[str, Any]], set[str]]] = deque([(start, [], {start})])
    while queue and len(paths) < limit:
        node_id, edges, seen = queue.popleft()
        if node_id == end and edges:
            paths.append(edges)
            continue
        for next_id, edge in adjacency.get(node_id, []):
            if next_id in seen:
                continue
            queue.append((next_id, [*edges, edge], {*seen, next_id}))
    return paths


def _flow_source(
    *,
    ir: dict[str, Any],
    figure: dict[str, Any],
    edge: dict[str, Any],
    nodes: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    source_node = nodes[str(edge.get("from_node_id") or "")]
    target_node = nodes[str(edge.get("to_node_id") or "")]
    condition = str(edge.get("condition_label") or "").strip()
    source_text = f"{source_node.get('text') or source_node.get('node_id')}"
    if condition:
        source_text += f" --[{condition}]--> "
    else:
        source_text += " --> "
    source_text += str(target_node.get("text") or target_node.get("node_id"))
    identity = {
        "source_document_id": ir.get("source_id"),
        "parse_run_id": ir.get("parse_run_id"),
        "document_ir_hash": ir.get("ir_hash"),
        "unit_kind": "figure_edge",
        "figure_id": figure.get("figure_id"),
        "graph_hash": figure.get("graph_hash"),
        "edge_id": edge.get("edge_id"),
        "from_node_id": edge.get("from_node_id"),
        "to_node_id": edge.get("to_node_id"),
    }
    return {
        "source_key": _source_key(identity),
        **identity,
        "claim_kind": "flow_relation",
        "source_bucket": "document_structure",
        "source_role": "flow_graph",
        "page_no": figure.get("page_no"),
        "bbox": figure.get("bbox"),
        "paragraph_id": f"figure:{figure.get('figure_id')}:edge:{edge.get('edge_id')}",
        "locator": f"figure:{figure.get('figure_id')}:edge:{edge.get('edge_id')}",
        "quote_text": source_text,
        "matched_excerpt": source_text,
        "raw_text_hash": _raw_hash(source_text),
    }


def _flow_root_source(
    *,
    ir: dict[str, Any],
    figure: dict[str, Any],
    root: dict[str, Any],
) -> dict[str, Any]:
    root_text = str(root.get("text") or root.get("node_id") or "")
    source_text = f"流程图起始步骤：{root_text}"
    identity = {
        "source_document_id": ir.get("source_id"),
        "parse_run_id": ir.get("parse_run_id"),
        "document_ir_hash": ir.get("ir_hash"),
        "unit_kind": "figure_root",
        "figure_id": figure.get("figure_id"),
        "graph_hash": figure.get("graph_hash"),
        "root_node_id": root.get("node_id"),
    }
    return {
        "source_key": _source_key(identity),
        **identity,
        "claim_kind": "flow_root",
        "source_bucket": "document_structure",
        "source_role": "flow_graph",
        "page_no": figure.get("page_no"),
        "bbox": figure.get("bbox"),
        "paragraph_id": f"figure:{figure.get('figure_id')}:root:{root.get('node_id')}",
        "locator": f"figure:{figure.get('figure_id')}:root:{root.get('node_id')}",
        "quote_text": source_text,
        "matched_excerpt": source_text,
        "raw_text_hash": _raw_hash(source_text),
    }


def _answer_flow(conn: Any, ir: dict[str, Any], question_text: str) -> dict[str, Any] | None:
    question = _normalize(question_text)
    figures = [figure for figure in ir.get("figures") or [] if isinstance(figure, dict)]
    if not figures:
        return None
    nodes_all = [node for node in ir.get("figure_nodes") or [] if isinstance(node, dict)]
    explicit = bool(_FLOW_EXPLICIT_RE.search(question_text))
    implicit = any(_mentioned(question, node.get("text")) for node in nodes_all)
    if not explicit and not implicit:
        return None
    reviews = _latest_graph_reviews(
        conn,
        str(ir.get("parse_run_id") or ""),
        [str(figure.get("figure_id") or "") for figure in figures],
    )
    if reviews is None:
        return _limitation(
            "figure_review_state_unavailable",
            "流程图复核状态暂时无法核验；本次不使用其路径或分支结论。",
            kind="flow",
        )
    nodes_by_figure: dict[str, list[dict[str, Any]]] = {}
    edges_by_figure: dict[str, list[dict[str, Any]]] = {}
    for node in nodes_all:
        nodes_by_figure.setdefault(str(node.get("figure_id") or ""), []).append(node)
    for edge in ir.get("figure_edges") or []:
        if isinstance(edge, dict):
            edges_by_figure.setdefault(str(edge.get("figure_id") or ""), []).append(edge)
    eligible: list[dict[str, Any]] = []
    for figure in figures:
        figure_id = str(figure.get("figure_id") or "")
        if _graph_matches_accepted_review(
            figure,
            nodes_by_figure.get(figure_id, []),
            edges_by_figure.get(figure_id, []),
            _effective_graph_review(
                figure,
                reviews.get(figure_id),
                current_parse_run_id=str(ir.get("parse_run_id") or ""),
            ),
        ):
            eligible.append(figure)
    if not eligible:
        return _limitation(
            "figure_structure_unavailable",
            "当前流程图尚未完成节点、连线和整图复核；本次不根据附近文字猜测路径或分支。",
            kind="flow",
        )

    # Figure selection is shared by root and node execution.  Generic process
    # words are removed before scoring, so neither branch can bind an unrelated
    # accepted graph merely because both texts say "患者就诊" or "诊疗流程".
    figure_scores: list[tuple[int, dict[str, Any]]] = []
    node_query_text = _flow_node_query_text(question_text)
    node_query = _normalize(node_query_text)
    for figure in eligible:
        figure_id = str(figure.get("figure_id") or "")
        figure_nodes_for_score = nodes_by_figure.get(figure_id, [])
        score = _flow_figure_relevance(
            question_text,
            figure,
            figure_nodes_for_score,
        )
        exact_nodes_for_score = [
            node for node in figure_nodes_for_score
            if _mentioned(node_query, node.get("text"))
        ]
        if exact_nodes_for_score:
            residual_topic = _flow_residual_topic(question_text, exact_nodes_for_score)
            residual_score = _flow_figure_topic_score(
                residual_topic,
                figure,
                figure_nodes_for_score,
            )
            if not residual_topic or _flow_relevance_is_strong(residual_score):
                score = max(
                    score,
                    20_000 + sum(len(_normalize(node.get("text"))) for node in exact_nodes_for_score),
                )
        figure_scores.append((score, figure))
    ranked_figures = sorted(
        figure_scores,
        key=lambda item: (-item[0], str(item[1].get("figure_id") or "")),
    )
    top_score = ranked_figures[0][0] if ranked_figures else 0
    top_figures = [figure for score, figure in ranked_figures if score == top_score]
    deictic_single_figure = bool(
        len(figures) == 1
        and len(eligible) == 1
        and _FLOW_DEICTIC_RE.search(question_text)
    )
    if (
        not ranked_figures
        or len(top_figures) != 1
        or (not _flow_relevance_is_strong(top_score) and not deictic_single_figure)
    ):
        return _limitation(
            "flow_root_ambiguous" if _FIRST_STEP_RE.search(question_text) else "flow_node_ambiguous",
            "已找到可核验流程图，但不能唯一绑定目标图；请补充页码、图题或疾病名称。",
            kind="flow",
        )
    figure = top_figures[0]
    figure_id = str(figure.get("figure_id") or "")
    figure_nodes = [
        node for node in nodes_by_figure.get(figure_id, [])
        if str(node.get("node_id") or "")
    ]
    figure_edges = edges_by_figure.get(figure_id, [])
    exact_mentions = [
        node for node in figure_nodes
        if _mentioned(node_query, node.get("text"))
    ]
    if exact_mentions:
        mentioned_nodes = exact_mentions
    else:
        node_scores: list[tuple[int, dict[str, Any]]] = []
        for node in figure_nodes:
            node_scores.append(
                (_flow_node_anchor_score(node_query_text, node.get("text")), node)
            )
        best_node_score = max((score for score, _ in node_scores), default=0)
        mentioned_nodes = [
            node for score, node in node_scores
            if score == best_node_score and _flow_relevance_is_strong(score)
        ]
    mentioned_nodes.sort(
        key=lambda node: (
            question.find(_normalize(node.get("text")))
            if question.find(_normalize(node.get("text"))) >= 0
            else len(question),
            -len(_normalize(node.get("text"))),
            str(node.get("node_id") or ""),
        )
    )

    incoming = {str(edge.get("to_node_id") or "") for edge in figure_edges}
    roots = [
        node for node in figure_nodes
        if str(node.get("node_id") or "") not in incoming
    ]
    root_question = bool(
        _FIRST_STEP_RE.search(question_text)
        and explicit
        and not _NEXT_RE.search(question_text)
    )
    non_root_mentions = [
        node for node in mentioned_nodes
        if (
            not roots
            or str(node.get("node_id") or "") != str(roots[0].get("node_id") or "")
        )
    ]
    pre_scope_non_root_anchor = False
    if root_question:
        pre_scope_text = _flow_pre_scope_text(question_text)
        for node in figure_nodes:
            node_id = str(node.get("node_id") or "")
            if roots and node_id == str(roots[0].get("node_id") or ""):
                continue
            score = _flow_node_anchor_score(pre_scope_text, node.get("text"))
            fragment = _flow_node_anchor_fragment(pre_scope_text, node.get("text"))
            if _flow_relevance_is_strong(score) and _FLOW_NODE_ACTION_RE.search(fragment):
                pre_scope_non_root_anchor = True
                break
    if root_question and not non_root_mentions and not pre_scope_non_root_anchor:
        if len(roots) != 1:
            return _limitation(
                "flow_root_ambiguous",
                "目标流程图没有唯一可核验的起始节点；请在解析内容中核对图例、入口和连线。",
                kind="flow",
            )
        root = roots[0]
        root_id = str(root.get("node_id") or "")
        if not any(str(edge.get("from_node_id") or "") == root_id for edge in figure_edges):
            return _limitation(
                "flow_root_edge_missing",
                "目标流程图的起始节点没有可核验的后续连线，不能形成结构答案。",
                kind="flow",
            )
        sources = [_flow_root_source(ir=ir, figure=figure, root=root)]
        return _direct(
            f"流程图的起始步骤：{str(root.get('text') or root.get('node_id') or '')}。",
            sources,
            kind="flow",
        )

    if not mentioned_nodes:
        return _limitation(
            "flow_node_ambiguous",
            "已找到可核验流程图，但问题尚不能唯一定位到一个起点/终点节点；请引用图中的节点文字。",
            kind="flow",
        )
    nodes = {
        str(node.get("node_id") or ""): node
        for node in figure_nodes
        if str(node.get("node_id") or "")
    }
    edges = figure_edges
    adjacency: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for edge in edges:
        adjacency.setdefault(str(edge.get("from_node_id") or ""), []).append((str(edge.get("to_node_id") or ""), edge))

    selected_edges: list[dict[str, Any]] = []
    answer_text = ""
    exhaustive_operation: str | None = None
    if _PATH_RE.search(question_text) and len(mentioned_nodes) >= 2:
        start = str(mentioned_nodes[0].get("node_id") or "")
        end = str(mentioned_nodes[-1].get("node_id") or "")
        paths = _find_paths(adjacency, start, end)
        if not paths:
            return _limitation("flow_path_not_found", "已核对的流程图中没有找到题述的有向路径。", kind="flow")
        if len(paths) > 1:
            return _limitation("flow_path_ambiguous", "已核对的流程图中存在多条路径；请补充分支条件。", kind="flow")
        selected_edges = paths[0]
        exhaustive_operation = "accepted_graph_unique_path"
        parts = [str(nodes[start].get("text") or start)]
        for edge in selected_edges:
            condition = str(edge.get("condition_label") or "").strip()
            target = nodes[str(edge.get("to_node_id") or "")]
            parts.append((f"--[{condition}]--> " if condition else "--> ") + str(target.get("text") or target.get("node_id")))
        answer_text = "流程图中的已核对路径：" + " ".join(parts) + "。"
    elif (_NEXT_RE.search(question_text) or _FIRST_STEP_RE.search(question_text)) and len(mentioned_nodes) == 1:
        start = str(mentioned_nodes[0].get("node_id") or "")
        selected_edges = [edge for _, edge in adjacency.get(start, [])]
        if not selected_edges:
            return _limitation("flow_outgoing_edge_missing", "该节点在已核对图中没有可引用的后续连线。", kind="flow")
        pieces: list[str] = []
        for edge in selected_edges:
            condition = str(edge.get("condition_label") or "").strip()
            target = nodes[str(edge.get("to_node_id") or "")]
            pieces.append((f"{condition} → " if condition else "") + str(target.get("text") or target.get("node_id")))
        answer_text = f"“{nodes[start].get('text') or start}”的下一步/分支：" + "；".join(pieces) + "。"
        exhaustive_operation = "accepted_graph_outgoing_edges"
    else:
        return _limitation(
            "flow_question_ambiguous",
            "请明确要查询的起点节点、终点节点或“下一步”节点。",
            kind="flow",
        )
    sources = [_flow_source(ir=ir, figure=figure, edge=edge, nodes=nodes) for edge in selected_edges]
    return _direct(
        answer_text,
        sources,
        kind="flow",
        exhaustive_sources=sources if exhaustive_operation else None,
        exhaustive_predicate={"operation": exhaustive_operation} if exhaustive_operation else None,
    )


def resolve_structural_question(conn: Any, context: dict[str, Any], question: str) -> dict[str, Any] | None:
    """Return a deterministic structural answer/limitation, else ``None`` for prose."""
    ir, error = _load_exact_ir(conn, context)
    if error is not None:
        # A canonical pinned run that became unreadable must fail closed.  A
        # legacy context has no structural owner to begin with; its raw
        # table/figure candidates are filtered later, so keyword matching alone
        # must not turn ordinary prose questions into an identity error.
        if (
            str(context.get("source_document_id") or "").strip()
            and str(context.get("parse_run_id") or "").strip()
            and (_TABLE_EXPLICIT_RE.search(str(question or "")) or _FLOW_EXPLICIT_RE.search(str(question or "")))
        ):
            return error
        return None
    assert ir is not None
    table = _answer_table(ir, question)
    if table is not None:
        file_id = str(context.get("library_file_id") or "").strip()
        if (
            file_id
            and str(table.get("missing_information") or "") in {
                "table_structure_untrusted",
                "table_structure_partially_untrusted",
                "table_matrix_drift",
                "table_cell_unknown",
                "table_marker_semantics_unknown",
            }
        ):
            table["review_context"] = {
                "file_id": file_id,
                "mode": "review",
                "target_kind": "table",
            }
            table["safe_actions"] = list(dict.fromkeys([
                *(table.get("safe_actions") or []),
                "review_document_structure",
            ]))
        return table
    return _answer_flow(conn, ir, question)


def _receipt_record(source: dict[str, Any], scope: dict[str, str]) -> dict[str, Any]:
    evidence = str(source.get("quote_text") or "")
    return {
        **dict(source),
        "unit_id": str(source.get("source_key") or ""),
        **scope,
        "evidence_text": evidence,
        "quote_text": evidence,
        "matched_excerpt": evidence,
        "evidence_text_hash": str(source.get("raw_text_hash") or ""),
    }


def wrap_structural_answer_result(
    answer: dict[str, Any],
    *,
    exact_document_scope: dict[str, Any],
) -> dict[str, Any]:
    """Wrap the trusted matrix/accepted-graph result without changing its core."""
    if str(answer.get("answer_status") or "") != "answered":
        return structural_limitation(
            str(answer.get("missing_information") or "structural_answer_unavailable")
        )
    try:
        scope = canonical_structural_scope(exact_document_scope)
    except StructuralReceiptError:
        return structural_limitation("structural_scope_requires_exact_canonical_document")
    kind = "flow" if str(answer.get("retrieval_path") or "").startswith("flow_") else "table"
    answer_sources = [
        item for item in answer.get("raw_block_matches") or [] if isinstance(item, dict)
    ]
    execution = answer.get("_structural_execution")
    exhaustive = isinstance(execution, dict) and execution.get("mode") == "exhaustive"
    selected_sources = (
        [item for item in execution.get("sources") or [] if isinstance(item, dict)]
        if exhaustive
        else answer_sources
    )
    # One matrix slot/graph edge is one replay unit even if the executor touched
    # it through two predicates.
    sources_by_id: dict[str, dict[str, Any]] = {}
    for source in selected_sources:
        source_id = str(source.get("source_key") or "").strip()
        if source_id:
            sources_by_id.setdefault(source_id, source)
    sources = list(sources_by_id.values())
    if not sources:
        return structural_limitation("structural_receipt_source_missing")
    if any(
        str(source.get("source_document_id") or "") != scope["source_document_id"]
        or str(source.get("parse_run_id") or "") != scope["parse_run_id"]
        or str(source.get("document_ir_hash") or "") != scope["document_ir_hash"]
        for source in sources
    ):
        return structural_limitation("structural_receipt_scope_mismatch")
    ids = [str(source["source_key"]) for source in sources]
    hashes = {str(source["source_key"]): str(source.get("raw_text_hash") or "") for source in sources}
    if any(not value for value in hashes.values()):
        return structural_limitation("structural_receipt_source_hash_missing")
    anchor_identity = {
        "table_ids": list(
            dict.fromkeys(str(item.get("table_id")) for item in sources if item.get("table_id"))
        ),
        "figure_ids": list(
            dict.fromkeys(str(item.get("figure_id")) for item in sources if item.get("figure_id"))
        ),
    }
    if exhaustive:
        empty_ids = [
            str(item["source_key"])
            for item in sources
            if str(item.get("cell_value_state") or "") == CELL_SOURCE_BLANK
        ]
        returned_ids = [unit_id for unit_id in ids if unit_id not in set(empty_ids)]
        receipt = issue_structural_receipt(
            kind=kind,
            exact_document_scope=scope,
            anchor_identity=anchor_identity,
            predicate=dict(execution.get("predicate") or {}),
            expected_unit_ids=ids,
            returned_unit_ids=returned_ids,
            empty_observed_unit_ids=empty_ids,
            unit_hashes=hashes,
            traversal_ledger=[{"unit_id": unit_id, "state": "empty_observed" if unit_id in set(empty_ids) else "returned"} for unit_id in ids],
        )
    else:
        receipt = issue_structural_lookup_receipt(
            kind=kind,
            exact_document_scope=scope,
            anchor_identity=anchor_identity,
            predicate={"operation": "exact_structural_lookup"},
            returned_unit_ids=ids,
            unit_hashes=hashes,
        )
    result = structural_result(
        receipt=receipt,
        records=[_receipt_record(source, scope) for source in sources],
    )
    result["answer_text"] = str(answer.get("answer_text") or "")
    result["answer_markdown"] = str(answer.get("answer_markdown") or "")
    result["structural_answer"] = {
        key: value for key, value in answer.items() if key != "_structural_execution"
    }
    return result


def resolve_structural_question_v3(
    conn: Any,
    context: dict[str, Any],
    question: str,
) -> dict[str, Any] | None:
    """Production structural entry over one exact active canonical scope."""

    def _with_result(
        answer: dict[str, Any],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        published = dict(answer)
        published["structural_result"] = result
        published["structural_receipt"] = result.get("receipt")
        published["complete"] = bool(result.get("complete"))
        try:
            assert_structural_completeness_language(
                "\n".join(
                    str(published.get(key) or "")
                    for key in ("answer_text", "answer_markdown")
                ),
                result,
            )
        except StructuralAnswerGuardError:
            blocked = _limitation(
                "structural_completeness_receipt_required",
                "该结构答案包含完整性表述，但没有可验证的完整遍历回执。",
                kind=str(result.get("kind") or "unknown"),
            )
            blocked["structural_result"] = structural_limitation(
                "structural_completeness_receipt_required"
            )
            return blocked
        return published

    def _limitation_from_result(
        result: dict[str, Any],
        *,
        kind: str,
    ) -> dict[str, Any]:
        code = str(result.get("limitation") or "structural_answer_unavailable")
        messages = {
            "structural_anchor_not_found": "没有找到与问题精确对应的结构锚点；请引用章节标题或列表所属章节。",
            "structural_anchor_ambiguous": "存在多个同名结构锚点；请补充完整章节路径。",
            "structural_anchor_unresolved": "该结构锚点处于未解析范围，不能声称完整遍历。",
            "structural_span_unresolved": "该结构范围含未解析单元，不能声称完整遍历。",
            "structural_artifact_verification_failed": "当前活动结构产物未通过一致性校验。",
        }
        answer = _limitation(
            code,
            messages.get(code, "当前结构范围不能形成可验证的完整答案。"),
            kind=kind,
        )
        answer["structural_result"] = result
        answer["structural_receipt"] = result.get("receipt")
        answer["complete"] = False
        return answer

    intent = classify_structural_question(question)
    if intent in {"section_enumeration", "list_enumeration"}:
        active, active_error = _load_active_structural_artifacts(conn, context)
        if active_error is not None or active is None:
            assert active_error is not None
            active_error["structural_result"] = structural_limitation(
                str(active_error.get("missing_information") or "structural_active_scope_unavailable")
            )
            return active_error
        kind = "section" if intent == "section_enumeration" else "list"
        explicit_selector = context.get("structural_anchor_selector")
        selector = (
            dict(explicit_selector)
            if isinstance(explicit_selector, dict)
            else exact_anchor_selector_from_question(
                active["structure_annotation"],
                kind=kind,
                question=question,
            )
        )
        result = execute_section_or_list_exhaustive(
            document_ir=active["document_ir"],
            structure_annotation=active["structure_annotation"],
            retrieval_projection=active["retrieval_projection"],
            kind=kind,
            anchor_selector=selector,
            document_scope_count=1,
        )
        if not result.get("receipt"):
            return _limitation_from_result(result, kind=kind)
        if not bool(result.get("complete")):
            partial = _limitation(
                "structural_exhaustive_partial",
                "已遍历精确结构范围，但其中存在空缺、未知或部分解析单元，不能声称结果完整。",
                kind=kind,
            )
            partial["structural_result"] = result
            partial["structural_receipt"] = result.get("receipt")
            partial["complete"] = False
            return partial
        sources: list[dict[str, Any]] = []
        for record in result.get("records") or []:
            if not isinstance(record, dict):
                continue
            identity = {
                "source_document_id": record.get("source_document_id"),
                "parse_run_id": record.get("parse_run_id"),
                "document_ir_hash": record.get("document_ir_hash"),
                "structure_annotation_id": record.get("structure_annotation_id"),
                "annotation_hash": record.get("annotation_hash"),
                "unit_kind": "projection_chunk",
                "projection_id": record.get("projection_id"),
                "chunk_id": record.get("chunk_id"),
                "evidence_text_hash": record.get("evidence_text_hash"),
            }
            sources.append(
                {
                    **dict(record),
                    "unit_kind": "projection_chunk",
                    "source_key": _source_key(identity),
                    "raw_text_hash": str(record.get("evidence_text_hash") or ""),
                    "source_role": "source_document",
                    "source_type": "paragraph",
                }
            )
        if str(result.get("status") or "") == "empty":
            answer_text = "已完整遍历该结构范围；原文中没有可返回的证据单元。"
        else:
            evidence_lines = [str(item.get("evidence_text") or "") for item in sources]
            answer_text = "该结构范围内的全部原文片段：\n" + "\n".join(
                f"- {line}" for line in evidence_lines if line
            )
        answer = _direct(
            answer_text,
            sources,
            kind=kind,
            absence_proven=str(result.get("status") or "") == "empty",
        )
        return _with_result(answer, result)

    answer = resolve_structural_question(conn, context, question)
    if answer is None:
        return None
    if str(answer.get("answer_status") or "") != "answered":
        limitation = structural_limitation(
            str(answer.get("missing_information") or "structural_answer_unavailable")
        )
        answer["structural_result"] = limitation
        answer["structural_receipt"] = None
        answer["complete"] = False
        return answer
    active, active_error = _load_active_structural_artifacts(conn, context)
    if active_error is not None or active is None:
        assert active_error is not None
        active_error["structural_result"] = structural_limitation(
            str(active_error.get("missing_information") or "structural_active_scope_unavailable")
        )
        return active_error
    wrapped = wrap_structural_answer_result(
        answer,
        exact_document_scope=active["exact_document_scope"],
    )
    if not wrapped.get("receipt"):
        return _limitation_from_result(
            wrapped,
            kind=(
                "flow"
                if str(answer.get("retrieval_path") or "").startswith("flow_")
                else "table"
            ),
        )
    structural_answer = dict(wrapped.get("structural_answer") or answer)
    return _with_result(structural_answer, wrapped)


def fail_closed_if_prose_used_structure(answer: dict[str, Any]) -> dict[str, Any]:
    """Second safety boundary: prose RAG may not publish raw table/figure claims."""
    if str(answer.get("answerability") or "") not in {"direct", "partial"}:
        return answer
    raw = [item for item in answer.get("raw_block_matches") or [] if isinstance(item, dict)]
    structural = [
        item for item in raw
        if str(item.get("paragraph_id") or "").startswith(("table:", "figure:"))
        or str(item.get("source_type") or "") in {"table", "table_row", "figure", "flowchart"}
    ]
    if not structural:
        return answer
    return _limitation(
        "structural_prose_fallback_blocked",
        "候选内容来自表格或图形投影，但本次没有通过逐槽/逐边结构执行；已停止生成结构性结论。",
        kind="unknown",
    )


def validate_structural_source(
    conn: Any,
    *,
    source: dict[str, Any],
    document_contexts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Reload one structural source from its exact immutable owner."""
    identity_keys = (
        "source_document_id",
        "parse_run_id",
        "document_ir_hash",
        "structure_annotation_id",
        "annotation_hash",
        "unit_kind",
        "projection_id",
        "chunk_id",
        "evidence_text_hash",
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
    )
    identity = {key: source.get(key) for key in identity_keys if source.get(key) not in {None, ""}}
    if _source_key(identity) != str(source.get("source_key") or ""):
        raise ValueError("document_source_identity_mismatch")
    source_document_id = str(source.get("source_document_id") or "")
    parse_run_id = str(source.get("parse_run_id") or "")
    owners = [
        context for context in document_contexts
        if isinstance(context, dict)
        and str(context.get("source_document_id") or "") == source_document_id
        and str(context.get("parse_run_id") or "") == parse_run_id
    ]
    if len(owners) != 1:
        raise ValueError("document_source_identity_mismatch")
    loaded = load_document_ir(conn, parse_run_id)
    ir = loaded.get("document_ir") or {}
    if (
        str(loaded.get("source_document_id") or "") != source_document_id
        or str(ir.get("ir_hash") or "") != str(source.get("document_ir_hash") or "")
    ):
        raise ValueError("document_source_hash_mismatch")
    source_text = str(source.get("quote_text") or "")
    if not source_text or _raw_hash(source_text) != str(source.get("raw_text_hash") or ""):
        raise ValueError("document_source_hash_mismatch")
    if str(source.get("unit_kind") or "") == "projection_chunk":
        active, active_error = _load_active_structural_artifacts(conn, owners[0])
        if active_error is not None or active is None:
            raise ValueError("document_source_identity_mismatch")
        scope = active["exact_document_scope"]
        if (
            str(source.get("projection_id") or "") != scope["projection_id"]
            or str(source.get("document_ir_hash") or "") != scope["document_ir_hash"]
            or str(source.get("structure_annotation_id") or "")
            != scope["structure_annotation_id"]
            or str(source.get("annotation_hash") or "") != scope["annotation_hash"]
        ):
            raise ValueError("document_source_identity_mismatch")
        chunk = next(
            (
                item
                for item in active["retrieval_projection"].get("chunks") or []
                if isinstance(item, dict)
                and str(item.get("chunk_id") or "") == str(source.get("chunk_id") or "")
            ),
            None,
        )
        if (
            not chunk
            or str(chunk.get("evidence_text") or "") != source_text
            or str(chunk.get("evidence_text_hash") or "")
            != str(source.get("evidence_text_hash") or "")
        ):
            raise ValueError("document_source_hash_mismatch")
        return {
            "source_key": source.get("source_key"),
            "source_kind": "document_structure",
            "trust_label": "已校验结构证据",
            "source_text": source_text,
            "complete_block_available": True,
            "page_no": source.get("page_no"),
            "locator": source.get("locator"),
            "source_role": source.get("source_role"),
            "raw_text_hash": source.get("raw_text_hash"),
            "matched_excerpt": source.get("matched_excerpt"),
        }
    if str(source.get("unit_kind") or "") == "table_slot":
        table = next(
            (item for item in ir.get("tables") or [] if str(item.get("table_id") or "") == str(source.get("table_id") or "")),
            None,
        )
        slot = next(
            (item for item in (table or {}).get("slot_map") or [] if str(item.get("slot_id") or "") == str(source.get("slot_id") or "")),
            None,
        )
        if (
            not table
            or not slot
            or str(table.get("matrix_status") or "") != TABLE_MATRIX_SAFE
            or str(table.get("slot_map_hash") or "") != str(source.get("slot_map_hash") or "")
            or str(slot.get("origin_cell_id") or "") != str(source.get("origin_cell_id") or "")
        ):
            raise ValueError("document_source_hash_mismatch")
        row_labels, column_labels = _table_axes(table)
        row = int(slot.get("row_index") or 0)
        column = int(slot.get("column_index") or 0)
        if row not in row_labels or column not in column_labels:
            raise ValueError("document_source_hash_mismatch")
        resolved = _resolved_slot(table, slot)
        claim_kind = str(source.get("claim_kind") or "")
        state = str(resolved.get("cell_value_state") or CELL_PARSE_UNKNOWN)
        if (
            claim_kind not in {"table_value", "table_blank", "table_comparison", "table_footnote"}
            or state == CELL_PARSE_UNKNOWN
            or (claim_kind == "table_blank" and state != CELL_SOURCE_BLANK)
            or (claim_kind in {"table_value", "table_footnote"} and state != CELL_SOURCE_VALUE)
        ):
            raise ValueError("document_source_hash_mismatch")
        reconstructed = _table_source(
            ir=ir,
            table=table,
            row_label=str(row_labels[row].get("text") or ""),
            column_label=str(column_labels[column].get("text") or ""),
            slot=resolved,
            claim_kind=claim_kind,
        )
    elif str(source.get("unit_kind") or "") in {"figure_edge", "figure_root"}:
        figure = next(
            (item for item in ir.get("figures") or [] if str(item.get("figure_id") or "") == str(source.get("figure_id") or "")),
            None,
        )
        figure_id = str(source.get("figure_id") or "")
        figure_nodes = [
            item for item in ir.get("figure_nodes") or []
            if isinstance(item, dict) and str(item.get("figure_id") or "") == figure_id
        ]
        figure_edges = [
            item for item in ir.get("figure_edges") or []
            if isinstance(item, dict) and str(item.get("figure_id") or "") == figure_id
        ]
        if not figure or str(figure.get("graph_hash") or "") != str(source.get("graph_hash") or ""):
            raise ValueError("document_source_hash_mismatch")
        reviews = _latest_graph_reviews(conn, parse_run_id, [str(source.get("figure_id") or "")])
        if reviews is None:
            raise ValueError("document_source_review_state_unavailable")
        review = _effective_graph_review(
            figure,
            reviews.get(str(source.get("figure_id") or "")),
            current_parse_run_id=parse_run_id,
        )
        if not _graph_matches_accepted_review(figure, figure_nodes, figure_edges, review):
            raise ValueError("document_source_hash_mismatch")
        nodes = {
            str(node.get("node_id") or ""): node
            for node in figure_nodes
            if str(node.get("node_id") or "")
        }
        if str(source.get("unit_kind") or "") == "figure_edge":
            edge = next(
                (
                    item for item in figure_edges
                    if str(item.get("edge_id") or "") == str(source.get("edge_id") or "")
                ),
                None,
            )
            if (
                not edge
                or str(edge.get("from_node_id") or "") != str(source.get("from_node_id") or "")
                or str(edge.get("to_node_id") or "") != str(source.get("to_node_id") or "")
                or str(edge.get("from_node_id") or "") not in nodes
                or str(edge.get("to_node_id") or "") not in nodes
            ):
                raise ValueError("document_source_hash_mismatch")
            reconstructed = _flow_source(ir=ir, figure=figure, edge=edge, nodes=nodes)
        else:
            root_node_id = str(source.get("root_node_id") or "")
            root = nodes.get(root_node_id)
            incoming = {str(edge.get("to_node_id") or "") for edge in figure_edges}
            roots = [node_id for node_id in nodes if node_id not in incoming]
            outgoing = [
                edge for edge in figure_edges
                if str(edge.get("from_node_id") or "") == root_node_id
            ]
            if not root or len(roots) != 1 or roots[0] != root_node_id or not outgoing:
                raise ValueError("document_source_hash_mismatch")
            reconstructed = _flow_root_source(ir=ir, figure=figure, root=root)
    else:
        raise ValueError("document_source_identity_mismatch")
    for key in ("source_key", "quote_text", "raw_text_hash", "locator", "paragraph_id", "claim_kind"):
        if reconstructed.get(key) != source.get(key):
            raise ValueError("document_source_hash_mismatch")
    return {
        "source_key": source.get("source_key"),
        "source_kind": "document_structure",
        "trust_label": "已校验结构证据",
        "source_text": source_text,
        "complete_block_available": True,
        "page_no": source.get("page_no"),
        "locator": source.get("locator"),
        "source_role": source.get("source_role"),
        "raw_text_hash": source.get("raw_text_hash"),
        "matched_excerpt": source.get("matched_excerpt"),
    }


__all__ = [
    "STRUCTURAL_ANSWER_CONTRACT",
    "build_structural_limitation",
    "fail_closed_if_prose_used_structure",
    "resolve_structural_question",
    "resolve_structural_question_v3",
    "select_structural_visual_page",
    "validate_structural_source",
    "wrap_structural_answer_result",
]
