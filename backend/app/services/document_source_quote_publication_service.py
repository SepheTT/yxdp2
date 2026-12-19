"""Fail-closed, full-unit excerpt publication for bound document_source_qa sessions.

This experiment deliberately has no medical answer contract. A model may only
select opaque Host-issued unit references. The Host validates and renders the
entire canonical child snapshots; model prose and model-proposed excerpts never
reach the public result.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.services.agent_runtime_contracts import canonical_bytes
from app.services.document_structure_contract import FIGURE_TEXT_KIND, FIGURE_TEXT_POLICY


BINDING_KEY = "controlled_excerpt_publication"
BINDING_SCHEMA_VERSION = "document-source-excerpt-binding/v1"
SELECTION_SCHEMA_VERSION = "document-source-reading-decision/v1"
PUBLICATION_SCHEMA_VERSION = "document-source-excerpt-publication/v2"
MULTI_PUBLICATION_SCHEMA_VERSION = "document-source-excerpt-publication/v3"
MEDICAL_PUBLICATION_SCHEMA_VERSION = "document-source-excerpt-publication/v4"
MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION = "document-source-excerpt-publication/v5"
STRUCTURED_MEDICAL_PUBLICATION_SCHEMA_VERSION = "document-source-excerpt-publication/v6"
STRUCTURED_MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION = "document-source-excerpt-publication/v7"
RESULT_CONTRACT_VERSION = "document-source-excerpt-answer/v1"
TEMPLATE_VERSION = "document-source-excerpt-literal-markdown/v2"
MULTI_TEMPLATE_VERSION = "document-source-excerpt-literal-markdown/v3"
MEDICAL_TEMPLATE_VERSION = "document-source-excerpt-literal-markdown/v4"
MEDICAL_MULTI_TEMPLATE_VERSION = "document-source-excerpt-literal-markdown/v5"
STRUCTURED_MEDICAL_TEMPLATE_VERSION = "document-source-excerpt-literal-markdown/v6"
STRUCTURED_MEDICAL_MULTI_TEMPLATE_VERSION = "document-source-excerpt-literal-markdown/v7"
MODE = "controlled_full_unit_excerpt"
SCOPE_CONTEXT_TYPE = "controlled_document_scope_qa"
MAX_MODEL_VISIBLE_UNITS = 5
MAX_SELECTED_UNITS = 4
MAX_MODEL_CALLS = 3
MAX_MODEL_INPUT_TOKENS = 16_000
NATIVE_MAX_MODEL_CALLS = 4
NATIVE_BOUNDED_MAX_MODEL_CALLS = 8
NATIVE_MODEL_INPUT_TOKEN_LIMIT = 24_000
DOCTOR_TEST_MAX_MODEL_CALLS = 16
DOCTOR_TEST_MODEL_INPUT_TOKEN_LIMIT = 48_000

STATUS_PUBLISHED = "published"
STATUS_NO_QUALIFIED_EXCERPT = "no_qualified_excerpt"
STATUS_RETRIEVAL_FAILED = "retrieval_failed"
STATUS_REVIEW_FAILED = "review_failed"
STATUS_REVIEW_INCOMPLETE = "review_incomplete"
STATUS_SOURCE_INVALID = "source_invalid"
STATUS_SELECTION_INVALID = "selection_invalid"
STATUS_EXPERIMENT_UNAVAILABLE = "experiment_unavailable"
RETRIEVAL_FAILURE_DIAGNOSTIC_KEYS = ("deadline_stage", "limitations")
STATUS_BUDGET_EXHAUSTED = "budget_exhausted"

_STATUS_TEXT = {
    "answer_construction_failed": "本次回答构造未通过校验，尚未发布答案；这不表示资料身份或原文校验失败。",
    "clarification_required": "请明确要依据哪一份资料（提供文档名称或选择文档）；本轮尚未查证或给出医学结论。",
    "completion_budget_exhausted": "本轮剩余查证与核验预算不足，未能完成回答。这不表示资料中没有相关依据。",
    STATUS_NO_QUALIFIED_EXCERPT: (
        "本轮未取得合格原文片段。该结果不表示所选资料证明相关事实不存在。"
    ),
    STATUS_RETRIEVAL_FAILED: "原文检索未完成，本轮未生成摘录。",
    STATUS_REVIEW_FAILED: "本次回答未通过审核，未发布答案；这不表示资料中没有相关依据。",
    STATUS_REVIEW_INCOMPLETE: "本次核验未完成，尚未发布答案；这不表示资料中没有相关依据。",
    STATUS_SOURCE_INVALID: "资料身份或原文校验失败，本轮未生成摘录。",
    STATUS_SELECTION_INVALID: "原文选择结果未通过校验，本轮未生成摘录。",
    STATUS_EXPERIMENT_UNAVAILABLE: "原文摘录实验当前不可用，本轮未生成回答。",
    STATUS_BUDGET_EXHAUSTED: "本轮输入预算不足，无法继续读取或完成摘录选择。",
}
_SHA256_URI_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class DocumentSourceReadingDecision(BaseModel):
    """The complete model-owned surface: navigation commands and refs only."""

    model_config = {"extra": "forbid"}

    schema_version: Literal["document-source-reading-decision/v1"]
    action: Literal["select", "find", "open", "stop"]
    selected_unit_refs: list[str] = Field(
        default_factory=list,
        max_length=MAX_SELECTED_UNITS,
    )
    literal_keyword: str = Field(default="", max_length=200)
    open_unit_refs: list[str] = Field(
        default_factory=list,
        max_length=MAX_SELECTED_UNITS,
    )


def _hash_bytes(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def _text_hash(value: str) -> str:
    return _hash_bytes(str(value).encode("utf-8"))


def _object_hash(value: Any) -> str:
    # RFC 8785, the form the Agent Runtime uses. String values are never
    # trimmed, case-folded, Unicode-normalized, or otherwise rewritten.
    return _hash_bytes(canonical_bytes(value))


def _document_identity(context: dict[str, Any]) -> dict[str, Any]:
    from app.services.supplemental_answer_source_service import CONTEXT_TYPE
    if context.get("context_type") == CONTEXT_TYPE:
        return dict(context["document_identity"])
    return {
        "document_id": str(context.get("source_document_id") or ""),
        "document_title": str(context.get("document_title") or ""),
        "parse_run_id": str(context.get("parse_run_id") or ""),
        "projection_id": str(context.get("retrieval_projection_id") or ""),
        "source_file_id": str(context.get("source_file_id") or ""),
        "source_file_sha256": str(context.get("source_file_sha256") or ""),
        "document_ir_hash": str(context.get("document_ir_hash") or ""),
    }


def controlled_scope_documents(context: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the exact server-frozen document members of an evidence scope."""

    if str(context.get("context_type") or "") == "document_source_qa":
        return [context]
    from app.services.supplemental_answer_source_service import source_contexts
    independent = source_contexts(context)
    documents = context.get("documents")
    if (
        str(context.get("context_type") or "") != SCOPE_CONTEXT_TYPE
        or not isinstance(documents, list)
        or (not documents and not independent)
        or any(
            not isinstance(item, dict)
            or str(item.get("context_type") or "") != "document_source_qa"
            for item in documents
        )
    ):
        raise ValueError("document_source_excerpt_context_invalid")
    identities = [_document_identity(item) for item in documents]
    if any(not all(identity.values()) for identity in identities):
        raise ValueError("document_source_excerpt_context_invalid")
    if len({identity["document_id"] for identity in identities}) != len(identities):
        raise ValueError("document_source_excerpt_context_invalid")
    shared_medical_contract = context.get("medical_evidence_contract")
    projected: list[dict[str, Any]] = []
    for item in documents:
        document = dict(item)
        # A multi-document enrollment freezes the medical evidence policy once
        # on the scope.  Reading and commit revalidation operate per document,
        # so carry that exact frozen policy into each projected member instead
        # of silently reverting those members to the legacy paragraph contract.
        if (
            isinstance(shared_medical_contract, dict)
            and "medical_evidence_contract" not in document
        ):
            document["medical_evidence_contract"] = dict(shared_medical_contract)
        projected.append(document)
    return projected + independent


def fixed_document_ocr_notice(context: dict[str, Any]) -> str:
    from app.services.document_composable_chat_service import BINDING_KEY as FIXED_DOCUMENT_BINDING
    from app.services.document_ocr_quality import EXCLUDED_PAGES, source_replacement_notice

    if FIXED_DOCUMENT_BINDING not in context:
        return ""
    document = controlled_scope_documents(context)[0]
    pages = document.get(EXCLUDED_PAGES)
    return "\n\n" + source_replacement_notice(_inline_markdown(document["document_title"]), pages) if pages else ""


def controlled_scope_identity(context: dict[str, Any]) -> dict[str, Any]:
    documents = controlled_scope_documents(context)
    if context.get("context_type") == "document_source_qa":
        return _document_identity(documents[0])
    return {
        "scope_kind": str(context.get("scope_kind") or ""),
        "documents": [_document_identity(item) for item in documents],
        "retrieval_policy": dict(context.get("controlled_retrieval_policy") or {}),
        **({"supplemental_answer_sources": context["supplemental_answer_sources"]}
           if "supplemental_answer_sources" in context else {}),
    }


def _context_for_candidate(
    context: dict[str, Any], candidate: dict[str, Any]
) -> dict[str, Any]:
    doc_id = str(candidate.get("doc_id") or "")
    matches = [
        item
        for item in controlled_scope_documents(context)
        if str(item.get("source_document_id") or "") == doc_id
    ]
    if len(matches) != 1:
        raise ValueError("document_source_excerpt_unit_invalid")
    return matches[0]


def bind_controlled_excerpt_publication(
    context: dict[str, Any],
) -> dict[str, Any]:
    """Return a copied context with a server-owned, identity-bound marker."""

    identity = controlled_scope_identity(context)
    bound = dict(context)
    bound[BINDING_KEY] = {
        "schema_version": BINDING_SCHEMA_VERSION,
        "mode": MODE,
        "document_identity_hash": _object_hash(identity),
    }
    return bound


def controlled_excerpt_binding_present(context: Any) -> bool:
    """Presence, including a malformed marker, owns the turn fail-closed."""

    return isinstance(context, dict) and BINDING_KEY in context


def controlled_excerpt_binding_state(context: Any) -> str:
    if not isinstance(context, dict) or BINDING_KEY not in context:
        return "unbound"
    binding = context.get(BINDING_KEY)
    if not isinstance(binding, dict) or set(binding) != {
        "schema_version",
        "mode",
        "document_identity_hash",
    }:
        return "invalid"
    try:
        identity = controlled_scope_identity(context)
    except ValueError:
        return "invalid"
    if (
        binding.get("schema_version") != BINDING_SCHEMA_VERSION
        or binding.get("mode") != MODE
        or binding.get("document_identity_hash")
        != _object_hash(identity)
    ):
        return "invalid"
    return "bound"


def _expected_evidence_scope(context: dict[str, Any]) -> dict[str, str]:
    return {
        "doc_id": str(context.get("source_document_id") or ""),
        "active_parse_run_id": str(context.get("parse_run_id") or ""),
        "active_projection_id": str(context.get("retrieval_projection_id") or ""),
        "retrieval_tier": "canonical",
    }


def _medical_evidence_contract(context: dict[str, Any]) -> dict[str, Any] | None:
    value = context.get("medical_evidence_contract")
    expected_v1 = {
        "schema_version": "medical-document-evidence-contract/v1",
        "supported_source_types": ["paragraph", "table_row"],
        "source_explicit_dosage": True,
        "patient_specific_decisions": False,
        "patient_applicability": "not_evaluated",
    }
    expected_v2 = {
        "schema_version": "medical-document-evidence-contract/v2",
        "supported_source_types": ["paragraph", "heading", "table_row"],
        "table_context_schema_version": "document-table-row-context/v1",
        "source_explicit_dosage": True,
        "patient_specific_decisions": False,
        "patient_applicability": "not_evaluated",
    }
    return dict(value) if value == expected_v1 or value == expected_v2 else None


def _structured_medical(context: dict[str, Any]) -> bool:
    contract = _medical_evidence_contract(context)
    return bool(contract and contract.get("schema_version") == "medical-document-evidence-contract/v2")


# Source types whose published identity includes the exact structural reference.
_STRUCTURAL_SOURCE_TYPES = {"table_row", "figure_text"}


def _figure_text_granted(context: dict[str, Any], document_context: dict[str, Any]) -> bool:
    """Figure text is granted only by the owning document's own frozen context."""
    return _structured_medical(context) and document_context.get("figure_text_policy") == FIGURE_TEXT_POLICY


def _validate_full_unit(
    context: dict[str, Any],
    candidate: Any,
) -> dict[str, Any]:
    if not isinstance(candidate, dict):
        raise ValueError("document_source_excerpt_unit_invalid")
    from app.services.supplemental_answer_source_service import owns, excerpt
    if owns(candidate):
        return excerpt(context, candidate)
    document_context = _context_for_candidate(context, candidate)
    expected_scope = _expected_evidence_scope(document_context)
    text = candidate.get("text")
    candidate_id = str(candidate.get("candidate_id") or "")
    chunk_id = str(candidate.get("chunk_id") or "")
    source_unit_id = str(candidate.get("source_unit_id") or "")
    evidence_text_hash = str(candidate.get("evidence_text_hash") or "")
    paragraph_id = str(candidate.get("paragraph_id") or "")
    page_no = candidate.get("page_no")
    exact_scope = candidate.get("exact_evidence_scope")
    source_identity = candidate.get("source_identity")
    child_identity = candidate.get("child_identity")
    source_type = str(candidate.get("source_type") or "")
    medical_contract = _medical_evidence_contract(context)
    structured_medical = _structured_medical(context)
    supported_types = (
        set(medical_contract["supported_source_types"])
        if medical_contract is not None
        else {"paragraph"}
    )
    if _figure_text_granted(context, document_context):
        supported_types.add("figure_text")
    structural_ref = candidate.get("structural_ref")
    if (
        not candidate_id
        or not chunk_id
        or str(candidate.get("child_id") or "") != chunk_id
        or not source_unit_id
        or not paragraph_id
        or not isinstance(page_no, int)
        or isinstance(page_no, bool)
        or page_no < 1
        or not isinstance(text, str)
        or not text
        or candidate.get("evidence_tier") != "source_document"
        or candidate.get("retrieval_tier") != "canonical"
        or source_type not in supported_types
        or str(candidate.get("doc_id") or "") != expected_scope["doc_id"]
        or str(candidate.get("parse_run_id") or "")
        != expected_scope["active_parse_run_id"]
        or str(candidate.get("projection_id") or "")
        != expected_scope["active_projection_id"]
        or exact_scope != expected_scope
        or not _SHA256_URI_RE.fullmatch(evidence_text_hash)
        or _text_hash(text) != evidence_text_hash
    ):
        raise ValueError("document_source_excerpt_unit_invalid")
    if source_type == "table_row" and (
        not isinstance(structural_ref, dict)
        or structural_ref.get("unit_kind") != "table_row"
        or structural_ref.get("structure_hydration_status") != "exact"
        or not isinstance(source_identity, dict)
        or source_identity.get("structural_ref") != structural_ref
    ):
        raise ValueError("document_source_excerpt_unit_invalid")
    if source_type == "table_row" and structured_medical:
        table_binding = structural_ref.get("table_context_binding")
        if (
            not isinstance(table_binding, dict)
            or table_binding.get("schema_version") != "document-table-row-context/v1"
            or table_binding.get("rendered_text_hash") != evidence_text_hash
            or str(table_binding.get("target_row_id") or "")
            != str(structural_ref.get("row_id") or "")
            or not isinstance(table_binding.get("component_cell_ids"), list)
            or not table_binding.get("component_cell_ids")
            or table_binding.get("relation_status")
            not in {
                "position_only",
                "matrix_inheritance_not_semantically_validated",
                "explicit_row_and_headers_only",
            }
        ):
            raise ValueError("document_source_excerpt_unit_invalid")
    if source_type == "figure_text":
        # Same identity, IR-binding and recognition-snapshot rule the reader applies.
        from app.services.document_source_reading_service import (
            DocumentSourceReadingError, _require_figure_text_identity)
        try:
            _require_figure_text_identity(candidate)
        except DocumentSourceReadingError as exc:
            raise ValueError("document_source_excerpt_unit_invalid") from exc
    if (
        not isinstance(child_identity, dict)
        or str(child_identity.get("child_id") or "") != chunk_id
        or child_identity.get("semantic_parent_id")
        != candidate.get("semantic_parent_id")
        or child_identity.get("child_order_in_parent")
        != candidate.get("child_order_in_parent")
    ):
        raise ValueError("document_source_excerpt_unit_invalid")
    if (
        not isinstance(source_identity, dict)
        or source_identity.get("exact_evidence_scope") != expected_scope
        or str(source_identity.get("doc_id") or "") != expected_scope["doc_id"]
        or str(source_identity.get("source_unit_id") or "") != source_unit_id
        or source_identity.get("page_no") != page_no
        or str(source_identity.get("paragraph_id") or "") != paragraph_id
        or str(source_identity.get("evidence_text_hash") or "")
        != evidence_text_hash
    ):
        raise ValueError("document_source_excerpt_unit_invalid")

    source_ref_payload = {
        "document": _document_identity(document_context),
        "candidate_id": candidate_id,
        "chunk_id": chunk_id,
        "source_unit_id": source_unit_id,
        "page_no": page_no,
        "paragraph_id": paragraph_id,
        "evidence_text_hash": evidence_text_hash,
        **({"source_type": source_type} if medical_contract is not None else {}),
        **({"structural_ref": structural_ref} if source_type in _STRUCTURAL_SOURCE_TYPES else {}),
    }
    result = {
        "unit_ref": candidate_id,
        "source_ref": _object_hash(source_ref_payload),
        "chunk_id": chunk_id,
        "source_unit_id": source_unit_id,
        "page_no": page_no,
        "locator": paragraph_id,
        "text": text,
        "content_hash": evidence_text_hash,
        "context_completeness": "not_evaluated",
        **({"source_type": source_type} if medical_contract is not None else {}),
        **({"structural_ref": dict(structural_ref)} if source_type in _STRUCTURAL_SOURCE_TYPES else {}),
    }
    if len(controlled_scope_documents(context)) > 1:
        result["document"] = _document_identity(document_context)
    if structured_medical and "evidence_recognition" in candidate:
        from app.services.document_evidence_status_service import validate_snapshot
        validate_snapshot(candidate["evidence_recognition"], result, _document_identity(document_context))
        result["evidence_recognition"] = candidate["evidence_recognition"]
    return result


def _inline_markdown(value: Any) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ")
    for marker in ("\\", "`", "*", "_", "[", "]", "<", ">"):
        text = text.replace(marker, "\\" + marker)
    return text


def _render_published(
    document: dict[str, Any] | None,
    excerpts: list[dict[str, Any]],
) -> str:
    lines = [
        "已取得以下原文展示单元。",
        "",
        "固定状态：仅完成来源身份、完整单元与内容哈希校验；"
        "未判断医学支持充分性、回答完整性或患者适用性。",
    ]
    for index, excerpt in enumerate(excerpts, start=1):
        owning_document = excerpt.get("document") or document or {}
        title = _inline_markdown(owning_document.get("document_title"))
        lines.extend(
            [
                "",
                f"### 原文单元 {index}",
                "",
                f"资料：{title}",
                (f"位置：第 {excerpt['page_no']} 页；" if excerpt["page_no"] is not None else "位置：") +
                f"{_inline_markdown(excerpt['locator'])}",
                f"来源标识：{excerpt['source_ref']}",
                "",
            ]
        )
        raw_text = excerpt["text"]
        longest_backtick_run = max(
            (len(match.group(0)) for match in re.finditer(r"`+", raw_text)),
            default=0,
        )
        fence = "`" * max(3, longest_backtick_run + 1)
        # A dynamically sized fenced block makes HTML comments, tags, links,
        # images, headings and line-leading Markdown markers literal. The raw
        # canonical text itself is neither escaped nor normalized.
        lines.extend([fence, raw_text, fence])
    return "\n".join(lines)


def _publication(
    *,
    context: dict[str, Any],
    status: str,
    excerpts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    documents = [_document_identity(item) for item in controlled_scope_documents(context)]
    multi = len(documents) > 1
    document = None if multi else documents[0]
    safe_excerpts = [dict(item) for item in excerpts or []]
    statuses = {item["source_ref"]: item.pop("evidence_recognition") for item in safe_excerpts if "evidence_recognition" in item}
    medical = _medical_evidence_contract(context) is not None
    structured_medical = _structured_medical(context)
    if status == STATUS_PUBLISHED:
        if not safe_excerpts:
            raise ValueError("document_source_excerpt_publication_invalid")
        body = _render_published(document, safe_excerpts)
    else:
        if status not in _STATUS_TEXT or safe_excerpts:
            raise ValueError("document_source_excerpt_publication_invalid")
        body = _STATUS_TEXT[status]
        if status == "clarification_required":
            from app.services.agent_composable_delivery_service import clarification_text
            body = clarification_text(body, context.get("delivery_requirement"), render_title=_inline_markdown)
    body += fixed_document_ocr_notice(context)
    sources = []
    for item in safe_excerpts:
        owner = item.get("document") or document or {}
        from app.services.supplemental_answer_source_service import owns, source_row
        if owns(item):
            sources.append(source_row(item))
            continue
        sources.append({
            "source_ref": item["source_ref"],
            "document_id": owner["document_id"],
            "document_title": owner["document_title"],
            "parse_run_id": owner["parse_run_id"],
            "projection_id": owner["projection_id"],
            "page_no": item["page_no"],
            "locator": item["locator"],
            "content_hash": item["content_hash"],
            **({"source_type": item["source_type"]} if medical else {}),
            **({"structural_ref": item["structural_ref"]} if item.get("source_type") in _STRUCTURAL_SOURCE_TYPES else {}),
        })
    payload = {
        "schema_version": (
            STRUCTURED_MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION if structured_medical and multi
            else STRUCTURED_MEDICAL_PUBLICATION_SCHEMA_VERSION if structured_medical
            else MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION if medical and multi
            else MEDICAL_PUBLICATION_SCHEMA_VERSION if medical
            else MULTI_PUBLICATION_SCHEMA_VERSION if multi
            else PUBLICATION_SCHEMA_VERSION
        ),
        "template_version": (
            STRUCTURED_MEDICAL_MULTI_TEMPLATE_VERSION if structured_medical and multi
            else STRUCTURED_MEDICAL_TEMPLATE_VERSION if structured_medical
            else MEDICAL_MULTI_TEMPLATE_VERSION if medical and multi
            else MEDICAL_TEMPLATE_VERSION if medical
            else MULTI_TEMPLATE_VERSION if multi
            else TEMPLATE_VERSION
        ),
        "mode": MODE,
        "status": status,
        "body_markdown": body,
        "rendered_body_hash": _text_hash(body),
        **({"documents": documents} if multi else {"document": document}),
        "excerpts": safe_excerpts,
        "sources": sources,
        "medical_support": "not_evaluated",
        "answer_completeness": "not_evaluated",
        "patient_applicability": "not_evaluated",
    }
    from app.services.document_evidence_status_service import extend_publication
    return extend_publication({**payload, "publication_hash": _object_hash(payload)}, statuses)


def _result(
    *,
    publication: dict[str, Any],
    retrieval_status: str,
    failure_kind: str | None,
    candidate_count: int,
    selected_count: int,
    reading_trace: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "contract_version": RESULT_CONTRACT_VERSION,
        "answer_status": (
            "answered"
            if publication["status"] == STATUS_PUBLISHED
            else "not_found_in_document"
            if publication["status"] == STATUS_NO_QUALIFIED_EXCERPT
            else "retrieval_error"
            if publication["status"] == STATUS_RETRIEVAL_FAILED
            else "experiment_unavailable"
            if publication["status"] == STATUS_EXPERIMENT_UNAVAILABLE
            else "generation_error"
        ),
        "answerability": "not_evaluated",
        "answer_text": "",
        "answer_markdown": publication["body_markdown"],
        "knowledge_citations": [],
        "raw_block_matches": [],
        "publication": publication,
        "retrieval_meta": {
            "status": retrieval_status,
            "failure_kind": failure_kind,
            "candidate_count": int(candidate_count),
            "selected_count": int(selected_count),
            "reading_trace": reading_trace or _new_reading_trace(),
        },
    }


def fixed_controlled_excerpt_result(
    context: dict[str, Any],
    *,
    status: str,
    retrieval_status: str,
    failure_kind: str | None,
    candidate_count: int = 0,
) -> dict[str, Any]:
    return _result(
        publication=_publication(context=context, status=status),
        retrieval_status=retrieval_status,
        failure_kind=failure_kind,
        candidate_count=candidate_count,
        selected_count=0,
    )


def build_controlled_excerpt_result_from_units(
    *,
    context: dict[str, Any],
    selected_candidates: list[dict[str, Any]],
    candidate_count: int,
    reading_trace: dict[str, Any],
) -> dict[str, Any]:
    """Build the Host-owned publication from already revalidated full units."""

    excerpts = [
        _validate_full_unit(context, candidate) for candidate in selected_candidates
    ]
    publication = _publication(
        context=context,
        status=STATUS_PUBLISHED,
        excerpts=excerpts,
    )
    return _result(
        publication=publication,
        retrieval_status="complete",
        failure_kind=None,
        candidate_count=max(int(candidate_count), len(excerpts)),
        selected_count=len(excerpts),
        reading_trace=reading_trace,
    )


def _validate_decision(
    value: Any,
    *,
    allowed_actions: set[str],
) -> DocumentSourceReadingDecision:
    try:
        decision = DocumentSourceReadingDecision.model_validate(value)
    except Exception as exc:
        raise ValueError("document_source_excerpt_selection_invalid") from exc
    if decision.action not in allowed_actions:
        raise ValueError("document_source_excerpt_selection_invalid")
    for refs in (decision.selected_unit_refs, decision.open_unit_refs):
        if any(not isinstance(ref, str) or not ref for ref in refs):
            raise ValueError("document_source_excerpt_selection_invalid")
        if len(set(refs)) != len(refs):
            raise ValueError("document_source_excerpt_selection_invalid")
    shapes = {
        "select": bool(decision.selected_unit_refs)
        and not decision.literal_keyword
        and not decision.open_unit_refs,
        "find": bool(decision.literal_keyword)
        and not decision.selected_unit_refs
        and not decision.open_unit_refs,
        "open": bool(decision.open_unit_refs)
        and not decision.selected_unit_refs
        and not decision.literal_keyword,
        "stop": not decision.selected_unit_refs
        and not decision.literal_keyword
        and not decision.open_unit_refs,
    }
    if not shapes[decision.action]:
        raise ValueError("document_source_excerpt_selection_invalid")
    return decision


def _default_select_units(
    selection_context: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    from app.llm.client import get_llm_client

    return get_llm_client().call_structured(
        task_name="document_source_excerpt_selection",
        context=selection_context,
        output_model=DocumentSourceReadingDecision,
        deterministic=True,
        response_json_schema=DocumentSourceReadingDecision.model_json_schema(),
    )


def _new_reading_trace() -> dict[str, Any]:
    return {
        "contract_version": "document-source-reading-trace/v1",
        "actions": [],
        "total_text_bytes": 0,
        "model_call_count": 0,
        "model_call_limit": MAX_MODEL_CALLS,
        "input_token_estimate": 0,
        "model_input_token_limit": MAX_MODEL_INPUT_TOKENS,
        "model_call_budget_exhausted": False,
        "model_input_budget_exhausted": False,
        "prompt_tokens": 0,
        "completion_tokens": 0,
    }


class _ModelBudgetError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _call_selector(
    trace: dict[str, Any],
    selector: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]],
    model_context: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    from app.services.document_ingest_contract import unicode_tokenizer_v1

    input_tokens = len(
        unicode_tokenizer_v1(
            json.dumps(model_context, ensure_ascii=False, separators=(",", ":"))
        )
    )
    if trace["model_call_count"] >= MAX_MODEL_CALLS:
        trace["model_call_budget_exhausted"] = True
        raise _ModelBudgetError("model_call_budget_exhausted")
    if trace["input_token_estimate"] + input_tokens > MAX_MODEL_INPUT_TOKENS:
        trace["model_input_budget_exhausted"] = True
        raise _ModelBudgetError("model_input_budget_exhausted")
    trace["model_call_count"] += 1
    trace["input_token_estimate"] += input_tokens
    raw_decision, model_meta = selector(model_context)
    meta = model_meta if isinstance(model_meta, dict) else {}
    usage = meta.get("usage") if isinstance(meta.get("usage"), dict) else meta
    trace["prompt_tokens"] += int(
        usage.get("prompt_tokens") or usage.get("promptTokens") or 0
    )
    trace["completion_tokens"] += int(
        usage.get("completion_tokens") or usage.get("completionTokens") or 0
    )
    return raw_decision, model_meta


def _record_read_action(
    trace: dict[str, Any],
    *,
    action: str,
    result: dict[str, Any],
) -> None:
    item = {"action": action, "status": str(result.get("status") or "unknown")}
    if action == "query":
        item.update(
            {
                "citeable_unit_count": len(result.get("citeable_units") or []),
                "navigation_context_count": len(result.get("navigation_contexts") or []),
                "omitted_complete_unit_count": int(
                    result.get("omitted_complete_unit_count") or 0
                ),
                "unsupported_unit_count": int(
                    result.get("unsupported_unit_count") or 0
                ),
                "candidate_limit_truncated": bool(
                    result.get("candidate_limit_truncated")
                ),
                "text_budget_exhausted": bool(
                    result.get("text_budget_exhausted")
                ),
            }
        )
    elif action == "find":
        item.update(
            {
                "returned_unit_count": int(result.get("returned_unit_count") or 0),
                "total_unit_matches": int(result.get("total_unit_matches") or 0),
                "truncated": bool(result.get("truncated")),
                "has_more": bool(result.get("has_more")),
                "continuation_available": bool(
                    result.get("continuation_available")
                ),
            }
        )
    elif action == "open":
        item.update(
            {
                "returned_unit_count": int(result.get("returned_unit_count") or 0),
                "truncated": bool(result.get("truncated")),
            }
        )
    trace["actions"].append(item)
    trace["total_text_bytes"] = int(result.get("consumed_bytes") or 0)


def build_controlled_excerpt_answer(
    conn: Any,
    *,
    context: dict[str, Any],
    question: str,
    scope: dict[str, Any],
    authorization_context: Any,
    collection_id: str = "",
    runtime_enabled: bool | None = None,
    retrieve_fn: Callable[..., tuple[list[dict[str, Any]], dict[str, Any]]] | None = None,
    select_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] | None = None,
    prepare_query_fn: Callable[..., dict[str, Any]] | None = None,
    find_fn: Callable[..., dict[str, Any]] | None = None,
    open_fn: Callable[..., dict[str, Any]] | None = None,
    hydrate_query_fn: Callable[..., list[dict[str, Any]]] | None = None,
    revalidate_query_fn: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Run bounded Query -> optional Find/Open -> Host-rendered publication."""

    binding_state = controlled_excerpt_binding_state(context)
    if binding_state != "bound":
        return fixed_controlled_excerpt_result(
            context,
            status=STATUS_SOURCE_INVALID,
            retrieval_status="not_started",
            failure_kind=f"binding_{binding_state}",
        )
    enabled = (
        bool(get_settings().document_source_quote_experiment_enabled)
        if runtime_enabled is None
        else bool(runtime_enabled)
    )
    if not enabled:
        return fixed_controlled_excerpt_result(
            context,
            status=STATUS_EXPERIMENT_UNAVAILABLE,
            retrieval_status="not_started",
            failure_kind="experiment_disabled",
        )

    if retrieve_fn is None:
        from app.services.document_dual_layer_rag_service import (
            keep_retrieval_order,
            retrieve_dual_layer_candidates,
        )

        retrieve_fn = retrieve_dual_layer_candidates
        retrieval_kwargs = {
            "rerank_fn": keep_retrieval_order,
            "prepare_query_embedding": True,
        }
    else:
        retrieval_kwargs = {}
    try:
        candidates, retrieval_meta = retrieve_fn(
            conn,
            query=str(question or ""),
            scope=scope,
            collection_id=collection_id,
            authorization_context=authorization_context,
            **retrieval_kwargs,
        )
    except Exception as exc:
        from app.services.document_source_reading_service import DocumentSourceReadingError
        source_invalid = isinstance(exc, DocumentSourceReadingError)
        return fixed_controlled_excerpt_result(
            context,
            status=STATUS_SOURCE_INVALID if source_invalid else STATUS_RETRIEVAL_FAILED,
            retrieval_status="failed",
            failure_kind=exc.code if source_invalid else type(exc).__name__,
        )

    retrieval_status = str(retrieval_meta.get("retrieval_status") or "unknown")
    if retrieval_status != "complete":
        return fixed_controlled_excerpt_result(
            context,
            status=STATUS_RETRIEVAL_FAILED,
            retrieval_status=retrieval_status,
            failure_kind=f"retrieval_{retrieval_status}",
            candidate_count=len(candidates),
        )
    from app.services.document_source_reading_service import (
        DocumentSourceReadingError,
        ReadingBudget,
        find_bound_units,
        open_bound_units,
        prepare_query_read,
        revalidate_query_candidates_before_model,
        revalidate_selected_query_units,
    )

    trace = _new_reading_trace()
    budget = ReadingBudget()
    query_reader = prepare_query_fn or prepare_query_read
    try:
        query_hydrator = (
            hydrate_query_fn or revalidate_query_candidates_before_model
        )
        candidates = query_hydrator(
            conn,
            question=str(question or ""),
            retrieval_meta=retrieval_meta,
            context=context,
            authorization_context=authorization_context,
            candidates=list(candidates),
        )
        query_read = query_reader(
            question=str(question or ""),
            candidates=list(candidates),
            retrieval_meta=retrieval_meta,
            context=context,
            budget=budget,
        )
        _record_read_action(trace, action="query", result=query_read)
    except DocumentSourceReadingError as exc:
        result = fixed_controlled_excerpt_result(
            context,
            status=STATUS_SOURCE_INVALID,
            retrieval_status="complete",
            failure_kind=exc.code,
            candidate_count=len(candidates),
        )
        result["retrieval_meta"]["reading_trace"] = trace
        return result
    except Exception as exc:
        result = fixed_controlled_excerpt_result(
            context,
            status=STATUS_SOURCE_INVALID,
            retrieval_status="complete",
            failure_kind="query_read_validation_failed:" + type(exc).__name__,
            candidate_count=len(candidates),
        )
        result["retrieval_meta"]["reading_trace"] = trace
        return result

    visible = list(query_read.get("citeable_units") or [])
    selector = select_fn or _default_select_units
    selection_context = {
        "schema_version": SELECTION_SCHEMA_VERSION,
        "phase": "query",
        "allowed_actions": ["select", "find", "stop"],
        "question": str(question or ""),
        "units": [
            {
                "unit_ref": str(candidate.get("candidate_id") or ""),
                "evidence_role": "complete_canonical_unit",
                "page_no": candidate.get("page_no"),
                "locator": str(candidate.get("paragraph_id") or ""),
                "text": str(candidate.get("text") or ""),
            }
            for candidate in visible
        ],
        "navigation_contexts": list(query_read.get("navigation_contexts") or []),
    }
    try:
        raw_decision, _model_meta = _call_selector(
            trace, selector, selection_context
        )
        decision = _validate_decision(
            raw_decision,
            allowed_actions={"select", "find", "stop"},
        )
    except _ModelBudgetError as exc:
        result = fixed_controlled_excerpt_result(
            context,
            status=STATUS_SELECTION_INVALID,
            retrieval_status="complete",
            failure_kind=exc.code,
            candidate_count=len(visible),
        )
        result["retrieval_meta"]["reading_trace"] = trace
        return result
    except Exception:
        result = fixed_controlled_excerpt_result(
            context,
            status=STATUS_SELECTION_INVALID,
            retrieval_status="complete",
            failure_kind="selection_contract_invalid",
            candidate_count=len(visible),
        )
        result["retrieval_meta"]["reading_trace"] = trace
        return result

    selected_candidates: list[dict[str, Any]] = []
    candidate_count = len(visible)
    if decision.action == "stop":
        result = fixed_controlled_excerpt_result(
            context,
            status=STATUS_NO_QUALIFIED_EXCERPT,
            retrieval_status="complete",
            failure_kind=None,
            candidate_count=candidate_count,
        )
        result["retrieval_meta"]["reading_trace"] = trace
        return result
    if decision.action == "select":
        by_ref = {
            str(candidate.get("candidate_id") or ""): candidate
            for candidate in visible
            if str(candidate.get("candidate_id") or "")
        }
        if any(ref not in by_ref for ref in decision.selected_unit_refs):
            result = fixed_controlled_excerpt_result(
                context,
                status=(
                    STATUS_NO_QUALIFIED_EXCERPT
                    if not visible
                    else STATUS_SELECTION_INVALID
                ),
                retrieval_status="complete",
                failure_kind="selected_unit_not_visible",
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        try:
            chosen = [by_ref[ref] for ref in decision.selected_unit_refs]
            query_revalidator = revalidate_query_fn or revalidate_selected_query_units
            selected_candidates = query_revalidator(
                conn,
                context=context,
                authorization_context=authorization_context,
                selected_candidates=chosen,
            )
        except DocumentSourceReadingError as exc:
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_SOURCE_INVALID,
                retrieval_status="complete",
                failure_kind=exc.code,
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        except Exception:
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_SOURCE_INVALID,
                retrieval_status="complete",
                failure_kind="query_selected_unit_revalidation_failed",
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
    elif decision.action == "find":
        finder = find_fn or find_bound_units
        try:
            find_result = finder(
                conn,
                context=context,
                authorization_context=authorization_context,
                keyword=decision.literal_keyword,
                budget=budget,
            )
            _record_read_action(trace, action="find", result=find_result)
        except DocumentSourceReadingError as exc:
            result = fixed_controlled_excerpt_result(
                context,
                status=(
                    STATUS_SOURCE_INVALID
                    if exc.code.startswith("reading_")
                    and "budget" not in exc.code
                    else STATUS_RETRIEVAL_FAILED
                ),
                retrieval_status="complete",
                failure_kind=exc.code,
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        except Exception as exc:
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_RETRIEVAL_FAILED,
                retrieval_status="complete",
                failure_kind="find_" + type(exc).__name__,
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        matches = list(find_result.get("matches") or [])
        candidate_count += len(matches)
        if find_result.get("status") != "matched" or not matches:
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_NO_QUALIFIED_EXCERPT,
                retrieval_status="complete",
                failure_kind="find_" + str(find_result.get("status") or "empty"),
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        open_context = {
            "schema_version": SELECTION_SCHEMA_VERSION,
            "phase": "find",
            "allowed_actions": ["open", "stop"],
            "question": str(question or ""),
            "matches": [
                {
                    key: item.get(key)
                    for key in (
                        "open_ref",
                        "evidence_role",
                        "complete_unit",
                        "page_no",
                        "locator",
                        "match_start",
                        "match_end",
                        "preview",
                        "preview_truncated",
                    )
                }
                for item in matches
            ],
            "find_state": {
                "truncated": bool(find_result.get("truncated")),
                "has_more": bool(find_result.get("has_more")),
                "continuation_available": bool(
                    find_result.get("continuation_available")
                ),
                "absence_inference_allowed": False,
            },
        }
        try:
            raw_open_decision, _open_model_meta = _call_selector(
                trace, selector, open_context
            )
            open_decision = _validate_decision(
                raw_open_decision,
                allowed_actions={"open", "stop"},
            )
        except _ModelBudgetError as exc:
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_SELECTION_INVALID,
                retrieval_status="complete",
                failure_kind=exc.code,
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        except Exception:
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_SELECTION_INVALID,
                retrieval_status="complete",
                failure_kind="open_selection_contract_invalid",
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        if open_decision.action == "stop":
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_NO_QUALIFIED_EXCERPT,
                retrieval_status="complete",
                failure_kind=None,
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        opener = open_fn or open_bound_units
        try:
            open_result = opener(
                conn,
                context=context,
                authorization_context=authorization_context,
                descriptors=matches,
                selected_open_refs=open_decision.open_unit_refs,
                budget=budget,
            )
            _record_read_action(trace, action="open", result=open_result)
            selected_candidates = list(open_result.get("complete_units") or [])
        except DocumentSourceReadingError as exc:
            result = fixed_controlled_excerpt_result(
                context,
                status=(
                    STATUS_SOURCE_INVALID
                    if "budget" not in exc.code
                    else STATUS_RETRIEVAL_FAILED
                ),
                retrieval_status="complete",
                failure_kind=exc.code,
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        except Exception as exc:
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_RETRIEVAL_FAILED,
                retrieval_status="complete",
                failure_kind="open_" + type(exc).__name__,
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        if not selected_candidates:
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_NO_QUALIFIED_EXCERPT,
                retrieval_status="complete",
                failure_kind="open_empty",
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        opened_by_ref = {
            str(candidate.get("candidate_id") or ""): candidate
            for candidate in selected_candidates
            if str(candidate.get("candidate_id") or "")
        }
        final_selection_context = {
            "schema_version": SELECTION_SCHEMA_VERSION,
            "phase": "open",
            "allowed_actions": ["select", "stop"],
            "question": str(question or ""),
            "units": [
                {
                    "unit_ref": ref,
                    "evidence_role": "complete_canonical_unit",
                    "page_no": candidate.get("page_no"),
                    "locator": str(candidate.get("paragraph_id") or ""),
                    "text": str(candidate.get("text") or ""),
                }
                for ref, candidate in opened_by_ref.items()
            ],
            "open_state": {
                "truncated": bool(open_result.get("truncated")),
                "complete_unit_count": len(opened_by_ref),
            },
        }
        try:
            raw_final_decision, _final_model_meta = _call_selector(
                trace, selector, final_selection_context
            )
            final_decision = _validate_decision(
                raw_final_decision,
                allowed_actions={"select", "stop"},
            )
        except _ModelBudgetError as exc:
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_SELECTION_INVALID,
                retrieval_status="complete",
                failure_kind=exc.code,
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        except Exception:
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_SELECTION_INVALID,
                retrieval_status="complete",
                failure_kind="final_selection_contract_invalid",
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        if final_decision.action == "stop":
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_NO_QUALIFIED_EXCERPT,
                retrieval_status="complete",
                failure_kind=None,
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        if any(ref not in opened_by_ref for ref in final_decision.selected_unit_refs):
            result = fixed_controlled_excerpt_result(
                context,
                status=STATUS_SELECTION_INVALID,
                retrieval_status="complete",
                failure_kind="selected_open_unit_not_visible",
                candidate_count=candidate_count,
            )
            result["retrieval_meta"]["reading_trace"] = trace
            return result
        selected_candidates = [
            opened_by_ref[ref] for ref in final_decision.selected_unit_refs
        ]

    try:
        excerpts = [
            _validate_full_unit(context, candidate)
            for candidate in selected_candidates
        ]
        publication = _publication(
            context=context,
            status=STATUS_PUBLISHED,
            excerpts=excerpts,
        )
    except Exception:
        result = fixed_controlled_excerpt_result(
            context,
            status=STATUS_SOURCE_INVALID,
            retrieval_status="complete",
            failure_kind="source_unit_validation_failed",
            candidate_count=candidate_count,
        )
        result["retrieval_meta"]["reading_trace"] = trace
        return result
    return _result(
        publication=publication,
        retrieval_status="complete",
        failure_kind=None,
        candidate_count=candidate_count,
        selected_count=len(excerpts),
        reading_trace=trace,
    )


def _validate_publication(
    publication: Any,
    *,
    context: dict[str, Any],
) -> None:
    from app.services.document_evidence_status_service import validate_extension
    if isinstance(publication, dict):
        publication = validate_extension(publication)
    if (
        isinstance(publication, dict)
        and publication.get("schema_version")
        in {
            "document-source-limited-explanation-publication/v1",
            "document-source-limited-explanation-publication/v2",
            "document-source-limited-explanation-publication/v3",
            "document-source-limited-explanation-publication/v4",
            "document-source-limited-explanation-publication/v5",
            "document-source-limited-explanation-publication/v6",
            "document-source-limited-explanation-publication/v7",
            "document-source-limited-explanation-publication/v8",
            "document-source-limited-explanation-publication/v9",
        }
    ):
        from app.services.document_source_limited_explanation_service import (
            validate_limited_explanation_publication,
        )

        validate_limited_explanation_publication(publication, context=context)
        return
    if not isinstance(publication, dict):
        raise ValueError("document_source_excerpt_publication_invalid")
    multi = publication.get("schema_version") in {
        MULTI_PUBLICATION_SCHEMA_VERSION, MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION,
        STRUCTURED_MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION,
    }
    medical = publication.get("schema_version") in {
        MEDICAL_PUBLICATION_SCHEMA_VERSION, MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION,
        STRUCTURED_MEDICAL_PUBLICATION_SCHEMA_VERSION,
        STRUCTURED_MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION,
    }
    structured_medical = publication.get("schema_version") in {
        STRUCTURED_MEDICAL_PUBLICATION_SCHEMA_VERSION,
        STRUCTURED_MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION,
    }
    if structured_medical != _structured_medical(context):
        raise ValueError("document_source_excerpt_publication_invalid")
    documents = [_document_identity(item) for item in controlled_scope_documents(context)]
    expected_keys = {
        "schema_version",
        "template_version",
        "mode",
        "status",
        "body_markdown",
        "rendered_body_hash",
        "documents" if multi else "document",
        "excerpts",
        "sources",
        "medical_support",
        "answer_completeness",
        "patient_applicability",
        "publication_hash",
    }
    if set(publication) != expected_keys:
        raise ValueError("document_source_excerpt_publication_invalid")
    payload = {
        key: value
        for key, value in publication.items()
        if key != "publication_hash"
    }
    if (
        publication["schema_version"]
        != (
            STRUCTURED_MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION if structured_medical and multi
            else STRUCTURED_MEDICAL_PUBLICATION_SCHEMA_VERSION if structured_medical
            else MEDICAL_MULTI_PUBLICATION_SCHEMA_VERSION if medical and multi
            else MEDICAL_PUBLICATION_SCHEMA_VERSION if medical
            else MULTI_PUBLICATION_SCHEMA_VERSION if multi
            else PUBLICATION_SCHEMA_VERSION
        )
        or publication["template_version"]
        != (
            STRUCTURED_MEDICAL_MULTI_TEMPLATE_VERSION if structured_medical and multi
            else STRUCTURED_MEDICAL_TEMPLATE_VERSION if structured_medical
            else MEDICAL_MULTI_TEMPLATE_VERSION if medical and multi
            else MEDICAL_TEMPLATE_VERSION if medical
            else MULTI_TEMPLATE_VERSION if multi
            else TEMPLATE_VERSION
        )
        or publication["mode"] != MODE
        or (
            publication["documents"]
            != documents
            if multi
            else publication["document"] != documents[0]
        )
        or publication["rendered_body_hash"]
        != _text_hash(str(publication["body_markdown"]))
        or publication["medical_support"] != "not_evaluated"
        or publication["answer_completeness"] != "not_evaluated"
        or publication["patient_applicability"] != "not_evaluated"
        or publication["publication_hash"] != _object_hash(payload)
    ):
        raise ValueError("document_source_excerpt_publication_invalid")
    figure_text_document_ids = {
        str(item.get("source_document_id") or "")
        for item in controlled_scope_documents(context)
        if _figure_text_granted(context, item)
    }
    for excerpt in publication["excerpts"]:
        from app.services.supplemental_answer_source_service import owns, revalidate_excerpt
        if owns(excerpt):
            revalidate_excerpt(context, excerpt)
            if excerpt["document"] not in documents:
                raise ValueError("document_source_excerpt_publication_invalid")
            continue
        expected_excerpt_keys = {
            "unit_ref",
            "source_ref",
            "chunk_id",
            "source_unit_id",
            "page_no",
            "locator",
            "text",
            "content_hash",
            "context_completeness",
        }
        if multi:
            expected_excerpt_keys.add("document")
        if medical:
            expected_excerpt_keys.add("source_type")
        if medical and excerpt.get("source_type") in _STRUCTURAL_SOURCE_TYPES:
            expected_excerpt_keys.add("structural_ref")
        if not isinstance(excerpt, dict) or set(excerpt) != expected_excerpt_keys:
            raise ValueError("document_source_excerpt_publication_invalid")
        document = excerpt.get("document") if multi else publication["document"]
        figure_text_granted = (
            isinstance(document, dict)
            and str(document.get("document_id") or "") in figure_text_document_ids
        )
        if (
            not str(excerpt["unit_ref"] or "")
            or not str(excerpt["chunk_id"] or "")
            or not str(excerpt["source_unit_id"] or "")
            or not str(excerpt["locator"] or "")
            or not isinstance(excerpt["page_no"], int)
            or isinstance(excerpt["page_no"], bool)
            or excerpt["page_no"] < 1
            or not isinstance(excerpt["text"], str)
            or not excerpt["text"]
            or excerpt["content_hash"] != _text_hash(excerpt["text"])
            or excerpt["context_completeness"] != "not_evaluated"
            or (
                medical
                and excerpt.get("source_type")
                not in (
                    {"paragraph", "heading", "table_row"}
                    if structured_medical
                    else {"paragraph", "table_row"}
                )
                | ({"figure_text"} if figure_text_granted else set())
            )
            or (
                medical and excerpt.get("source_type") == "table_row"
                and (
                    not isinstance(excerpt.get("structural_ref"), dict)
                    or excerpt["structural_ref"].get("unit_kind") != "table_row"
                    or excerpt["structural_ref"].get("structure_hydration_status") != "exact"
                )
            )
            or (
                excerpt.get("source_type") == "figure_text"
                and (
                    not isinstance(excerpt.get("structural_ref"), dict)
                    or excerpt["structural_ref"].get("unit_kind") != FIGURE_TEXT_KIND
                    or excerpt["structural_ref"].get("figure_text_policy") != FIGURE_TEXT_POLICY
                    or excerpt["structural_ref"].get("text_only") is not True
                    or excerpt["structural_ref"].get("structure_hydration_status") != "exact"
                )
            )
        ):
            raise ValueError("document_source_excerpt_publication_invalid")
        if multi and document not in publication["documents"]:
            raise ValueError("document_source_excerpt_publication_invalid")
        expected_source_ref = _object_hash(
            {
                "document": document,
                "candidate_id": excerpt["unit_ref"],
                "chunk_id": excerpt["chunk_id"],
                "source_unit_id": excerpt["source_unit_id"],
                "page_no": excerpt["page_no"],
                "paragraph_id": excerpt["locator"],
                "evidence_text_hash": excerpt["content_hash"],
                **({"source_type": excerpt["source_type"]} if medical else {}),
                **({"structural_ref": excerpt["structural_ref"]} if excerpt.get("source_type") in _STRUCTURAL_SOURCE_TYPES else {}),
            }
        )
        if excerpt["source_ref"] != expected_source_ref:
            raise ValueError("document_source_excerpt_publication_invalid")
    expected = _publication(
        context=context,
        status=str(publication["status"]),
        excerpts=list(publication["excerpts"]),
    )
    if publication != expected:
        raise ValueError("document_source_excerpt_publication_invalid")


def validate_controlled_excerpt_result_for_commit(
    result: Any,
    *,
    context: dict[str, Any],
) -> dict[str, Any]:
    """Fail closed immediately before the existing append/SSE boundary."""

    try:
        if not isinstance(result, dict) or set(result) - {"publication_outcome", "publication_issues"} != {
            "contract_version",
            "answer_status",
            "answerability",
            "answer_text",
            "answer_markdown",
            "knowledge_citations",
            "raw_block_matches",
            "publication",
            "retrieval_meta",
        }:
            raise ValueError("document_source_excerpt_result_invalid")
        if (
            result["contract_version"] != RESULT_CONTRACT_VERSION
            or result["answerability"] != "not_evaluated"
            or result["answer_text"] != ""
            or result["knowledge_citations"] != []
            or result["raw_block_matches"] != []
        ):
            raise ValueError("document_source_excerpt_result_invalid")
        _validate_publication(result["publication"], context=context)
        if "publication_outcome" in result or "publication_issues" in result:
            publication = result["publication"]
            expected_outcome = publication.get("publication_outcome", "verified" if publication.get("status") == STATUS_PUBLISHED else "withheld")
            if (result.get("publication_outcome") != expected_outcome
                    or result.get("publication_issues") != publication.get("publication_issues", [])):
                raise ValueError("document_source_excerpt_result_invalid")
        if result["answer_markdown"] != result["publication"]["body_markdown"]:
            raise ValueError("document_source_excerpt_result_invalid")
        retrieval_meta = result["retrieval_meta"]
        if not isinstance(retrieval_meta, dict):
            raise ValueError("document_source_excerpt_result_invalid")
        # A retrieval failure may carry its deadline diagnostics so the user
        # sees "retrieval incomplete" instead of a source-identity failure.
        failure_diagnostics = {
            key: retrieval_meta[key]
            for key in RETRIEVAL_FAILURE_DIAGNOSTIC_KEYS
            if key in retrieval_meta
        }
        if set(retrieval_meta) - set(failure_diagnostics) != {
            "status",
            "failure_kind",
            "candidate_count",
            "selected_count",
            "reading_trace",
        } or (failure_diagnostics and (
            result["publication"]["status"] != STATUS_RETRIEVAL_FAILED
            or not isinstance(failure_diagnostics.get("deadline_stage", ""), str)
            or not isinstance(failure_diagnostics.get("limitations", []), list)
            or not all(isinstance(item, str) for item in failure_diagnostics.get("limitations", []))
        )):
            raise ValueError("document_source_excerpt_result_invalid")
        candidate_count = retrieval_meta["candidate_count"]
        selected_count = retrieval_meta["selected_count"]
        expected_selected_count = len(result["publication"]["excerpts"])
        if (
            not isinstance(candidate_count, int)
            or isinstance(candidate_count, bool)
            or candidate_count < 0
            or not isinstance(selected_count, int)
            or isinstance(selected_count, bool)
            or selected_count != expected_selected_count
            or selected_count > candidate_count
        ):
            raise ValueError("document_source_excerpt_result_invalid")
        reading_trace = retrieval_meta["reading_trace"]
        trace_keys = {
                "contract_version",
                "actions",
                "total_text_bytes",
                "model_call_count",
                "model_call_limit",
                "input_token_estimate",
                "model_input_token_limit",
                "model_call_budget_exhausted",
                "model_input_budget_exhausted",
                "prompt_tokens",
                "completion_tokens",
            }
        trace_version = (
            str(reading_trace.get("contract_version") or "")
            if isinstance(reading_trace, dict)
            else ""
        )
        if trace_version == "document-source-reading-trace/v3":
            trace_keys.add("cumulative_model_input_limit_enabled")
        if (
            not isinstance(reading_trace, dict)
            or set(reading_trace) != trace_keys
            or reading_trace["contract_version"]
            not in {
                "document-source-reading-trace/v1",
                "document-source-reading-trace/v2",
                "document-source-reading-trace/v3",
            }
            or not isinstance(reading_trace["actions"], list)
            or any(
                not isinstance(reading_trace[key], int)
                or isinstance(reading_trace[key], bool)
                or reading_trace[key] < 0
                for key in (
                    "total_text_bytes",
                    "model_call_count",
                    "input_token_estimate",
                    "prompt_tokens",
                    "completion_tokens",
                )
            )
            or (
                reading_trace["contract_version"]
                == "document-source-reading-trace/v1"
                and reading_trace["model_call_limit"]
                not in {MAX_MODEL_CALLS, NATIVE_MAX_MODEL_CALLS}
            )
            or (
                reading_trace["contract_version"]
                == "document-source-reading-trace/v2"
                and reading_trace["model_call_limit"]
                != NATIVE_BOUNDED_MAX_MODEL_CALLS
            )
            or (
                reading_trace["contract_version"]
                == "document-source-reading-trace/v3"
                and (
                    reading_trace["model_call_limit"] != DOCTOR_TEST_MAX_MODEL_CALLS
                    or reading_trace["model_input_token_limit"]
                    != DOCTOR_TEST_MODEL_INPUT_TOKEN_LIMIT
                    or reading_trace["cumulative_model_input_limit_enabled"] is not False
                )
            )
            or (
                reading_trace["contract_version"] != "document-source-reading-trace/v3"
                and reading_trace["model_input_token_limit"]
                not in {MAX_MODEL_INPUT_TOKENS, NATIVE_MODEL_INPUT_TOKEN_LIMIT}
            )
            or not isinstance(reading_trace["model_call_budget_exhausted"], bool)
            or not isinstance(reading_trace["model_input_budget_exhausted"], bool)
        ):
            raise ValueError("document_source_excerpt_result_invalid")
        expected_result = _result(
            publication=result["publication"],
            retrieval_status=str(retrieval_meta["status"]),
            failure_kind=retrieval_meta["failure_kind"],
            candidate_count=candidate_count,
            selected_count=selected_count,
            reading_trace=reading_trace,
        )
        expected_result["retrieval_meta"].update(failure_diagnostics)
        if "publication_outcome" in result:
            expected_result.update(publication_outcome=expected_outcome, publication_issues=result["publication_issues"])
        if result != expected_result:
            raise ValueError("document_source_excerpt_result_invalid")
        return result
    except Exception:
        return fixed_controlled_excerpt_result(
            context,
            status=STATUS_SOURCE_INVALID,
            retrieval_status="validation_failed",
            failure_kind="publication_commit_validation_failed",
        )


def revalidate_controlled_excerpt_sources_for_commit(
    conn: Any,
    result: dict[str, Any],
    *,
    context: dict[str, Any],
    authorization_context: Any,
    cited_version: bool = False,
) -> dict[str, Any]:
    """Re-read current source units immediately before append/SSE.

    ``cited_version`` is only for showing an already committed publication: its
    exact units are re-read from the previously activated version they were
    cited from. Permission, availability and every unit comparison still apply.
    """

    guarded = validate_controlled_excerpt_result_for_commit(result, context=context)
    if guarded["publication"]["status"] != STATUS_PUBLISHED:
        return guarded
    try:
        from app.services.document_source_reading_service import (
            DocumentSourceReadingError,
            revalidate_publication_excerpts,
        )

        excerpts = list(guarded["publication"]["excerpts"])
        publication = guarded["publication"]
        document_contexts = controlled_scope_documents(context)
        contexts_by_id = {
            str(item.get("source_document_id") or ""): item
            for item in document_contexts
        }
        owned_by_id: dict[str, list[dict[str, Any]]] = {
            document_id: [] for document_id in contexts_by_id
        }
        single_document_id = next(iter(contexts_by_id)) if len(contexts_by_id) == 1 else ""
        for excerpt in excerpts:
            from app.services.supplemental_answer_source_service import owns, revalidate_excerpt
            if owns(excerpt):
                revalidate_excerpt(context, excerpt, actor=authorization_context.actor_user_id)
                continue
            document_id = str(
                (excerpt.get("document") or {}).get("document_id")
                or single_document_id
            )
            if document_id not in contexts_by_id:
                raise ValueError("document_source_excerpt_unit_invalid")
            owned_by_id[document_id].append(excerpt)
        if sum(len(items) for items in owned_by_id.values()) != sum(not owns(item) for item in excerpts):
            raise ValueError("document_source_excerpt_unit_invalid")
        for document_id, document_context in contexts_by_id.items():
            owned = owned_by_id[document_id]
            if owned:
                # The medical source-type grant belongs to the frozen scope,
                # while each child context carries only its document identity.
                # Preserve the grant when revalidating one owning document;
                # otherwise a valid table_row is accepted by the tool and then
                # incorrectly downgraded to paragraph-only by the finalizer.
                # The figure-text grant is frozen on each document entry
                # itself, so the copied child context already carries it; it
                # is never inherited from the scope.
                scoped_context = dict(document_context)
                if "medical_evidence_contract" in context:
                    scoped_context["medical_evidence_contract"] = context[
                        "medical_evidence_contract"
                    ]
                revalidate_publication_excerpts(
                    conn,
                    context=scoped_context,
                    authorization_context=authorization_context,
                    excerpts=owned,
                    cited_version=cited_version,
                    **({"evidence_status_by_source_ref": publication["evidence_status_by_source_ref"]}
                       if "evidence_status_by_source_ref" in publication else {}),
                )
        return guarded
    except DocumentSourceReadingError as exc:
        return fixed_controlled_excerpt_result(
            context,
            status=STATUS_SOURCE_INVALID,
            retrieval_status="validation_failed",
            failure_kind=exc.code,
        )
    except Exception:
        return fixed_controlled_excerpt_result(
            context,
            status=STATUS_SOURCE_INVALID,
            retrieval_status="validation_failed",
            failure_kind="commit_source_revalidation_failed",
        )
