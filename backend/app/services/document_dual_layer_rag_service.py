from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import unicodedata
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.config import get_settings
from app.core.database import fetch_all
from app.llm.embedding import embed_texts_with_status
from app.llm.client import get_llm_client
from app.llm.model_router import resolve_task_model
from app.retrieval.reranker import rerank
from app.services.document_distillation_skill_projection_service import projection_asset_id
from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    RequestedScope,
    RetrievedContextBundle,
    search as search_documents,
)
from app.services.knowledge_item_service import (
    analyze_source_grounding_text,
    build_approved_source_grounding_candidates,
    score_source_grounding_text,
)


ANSWERABILITY_TASK = "document_rag_answerability"
ANSWERABILITY_V2_TASK = "document_rag_answerability_v2"
ANSWERABILITY_V2_MODEL = "qwen3.6-27b"
ANSWERABILITY_V2_QUERY_EMBEDDING_TIMEOUT_SECONDS = 2.5
ANSWERABILITY_V2_RETRIEVAL_DEADLINE_SECONDS = 3.5
# Model calls always see at most 12 candidates. Only the source-document raw
# bucket keeps a deeper pool so a literally supported paragraph that ranks
# below 12 can still reach the deep check (T3 evidence: the frozen consensus
# document ranks two supported paragraphs at 14).
ANSWERABILITY_V2_MODEL_CANDIDATE_LIMIT = 12
ANSWERABILITY_V2_SOURCE_CANDIDATE_POOL_LIMIT = 36
# The offered and the accepted per-unit span set must be the same set.
V2_UNIT_SPAN_LIMIT = 3
V2_AMBIGUOUS_COMPOUND_CLARIFICATION = (
    "这个问题包含多个需要分别回答的内容，但当前无法可靠拆分。请把各个问题分开提问。"
)
EvidenceTier = Literal["approved_knowledge", "source_document"]
Answerability = Literal["direct", "partial", "none", "needs_clarification", "conflict"]
DecisionStatus = Literal["ok", "schema_invalid", "model_error", "contract_invalid"]
_AGE_RANGE_QUERY_RE = re.compile(r"(?:适用|使用)?年龄(?:范围|范畴|限制)|多大年龄|几岁(?:以上|以下)?")


class DocumentRagAnswerabilityResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answerability: Answerability = "none"
    answer_text: str = ""
    selected_candidate_ids: list[str] = Field(default_factory=list)
    missing_information: str = ""
    clarifying_question: str = ""


class DefaultAgentKbSupportV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    exact_quote: str


class DefaultAgentKbResolvedClaimV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_unit_id: str
    text: str
    supports: list[DefaultAgentKbSupportV2] = Field(min_length=1)


class DefaultAgentKbSupportWireV2(BaseModel):
    """Model-output boundary for one support, and only there.

    A provider can echo an extra key inside a support object even though the
    response schema it received declares `additionalProperties: false` — an
    observed `ty` key failed the whole decision as `schema_invalid` and threw
    away an otherwise valid, fully constrained answer. Unknown keys are
    discarded here so they can never reach evidence validation or persisted
    output; `candidate_id` and `exact_quote` stay mandatory, and the final
    `DefaultAgentKbSupportV2` keeps `extra="forbid"` as the second gate.
    """

    model_config = ConfigDict(extra="ignore")

    candidate_id: str
    exact_quote: str


class DefaultAgentKbResolvedClaimWireV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_unit_id: str
    # Accepted only for compatibility with injected unit-test call functions.
    # The production function schema intentionally omits this duplicate field;
    # the host derives final claim.text from the validated exact_quote.
    text: str = ""
    supports: list[DefaultAgentKbSupportWireV2] = Field(min_length=1)


class DefaultAgentKbUnresolvedClaimV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_unit_id: str
    text: str
    reason: Literal["not_found", "needs_clarification", "conflict"]


class DefaultAgentKbDecisionAuditV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: str = ANSWERABILITY_V2_TASK
    model_name: str = ""
    model_id: str | None = None
    prompt_hash: str = ""
    llm_mode: Literal[
        "remote", "mock", "remote_fallback", "error", "not_called"
    ] = "error"
    validation_status: Literal["valid", "schema_invalid", "model_error", "contract_invalid"] = "valid"
    validation_error_kind: str = ""
    candidate_ids_valid: bool = False
    extractive_claims_valid: bool = False
    # Question units demoted because an explicit cardinal request was answered
    # by a quote that does not state that count.
    incomplete_cardinal_units: list[str] = Field(default_factory=list)
    fallback_used: bool = False
    duration_ms: int = 0


class _DefaultAgentKbDecisionStateV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["default_agent_kb_decision_v2"]
    decision_status: DecisionStatus
    answerability: Answerability | None
    unresolved_claims: list[DefaultAgentKbUnresolvedClaimV2] = Field(default_factory=list)
    clarifying_question: str = ""

    @model_validator(mode="after")
    def _validate_state(self) -> "_DefaultAgentKbDecisionStateV2":
        if self.decision_status != "ok":
            if self.answerability is not None or self.resolved_claims or self.unresolved_claims:
                raise ValueError("error_decision_must_not_contain_answer")
            return self
        if self.answerability is None:
            raise ValueError("ok_decision_requires_answerability")
        if self.answerability == "direct":
            if not self.resolved_claims or self.unresolved_claims:
                raise ValueError("direct_state_invalid")
        elif self.answerability == "partial":
            if not self.resolved_claims or not self.unresolved_claims:
                raise ValueError("partial_state_invalid")
        elif self.answerability in {"none", "needs_clarification", "conflict"}:
            if self.resolved_claims:
                raise ValueError("non_conclusive_state_has_resolved_claims")
        if self.answerability == "needs_clarification" and not self.clarifying_question.strip():
            raise ValueError("clarification_question_required")
        return self


class DefaultAgentKbDecisionWireV2(_DefaultAgentKbDecisionStateV2):
    resolved_claims: list[DefaultAgentKbResolvedClaimWireV2] = Field(
        default_factory=list
    )


class DefaultAgentKbDecisionV2(_DefaultAgentKbDecisionStateV2):
    resolved_claims: list[DefaultAgentKbResolvedClaimV2] = Field(default_factory=list)
    audit: DefaultAgentKbDecisionAuditV2 = Field(default_factory=DefaultAgentKbDecisionAuditV2)


def canonicalize_extractive_text(value: Any) -> str:
    normalized = unicodedata.normalize("NFC", str(value or ""))
    return re.sub(r"\s+", " ", normalized).strip()


def _v2_grounding_query(question: str) -> str:
    normalized = canonicalize_extractive_text(question)
    focused = re.sub(
        r"请只依据当前可读正式知识库或文献原文回答[。.]?$",
        "",
        normalized,
    ).strip()
    return focused or normalized


# The only compound grammar in scope: `X 的 A 和 B 分别 <predicate>`.
# A general Chinese clause parser is explicitly out of scope; a bare `和/及`
# split would corrupt medical concepts such as 症状和体征 or 安全性及有效性.
_V2_COMPOUND_RESPECTIVE_RE = re.compile(
    r"^(?P<x>.+?)\s*的\s*(?P<a>\S+?)\s*(?:和|以及)\s*(?P<b>\S+?)"
    r"\s*分别\s*(?P<predicate>是什么|有哪些|为何)$"
)
_V2_UNIT_PUNCTUATION_RE = re.compile(
    r"[，,、。．；;：:？?！!…～~（）()\[\]{}<>《》「」『』\"'“”‘’/\\|]"
)

# A question may frame itself against the document ("文中提到…", "…被归为哪类…").
# Those tokens describe the act of asking, never the clinical content, and can
# never appear in body prose. Leaving them in the span-scoring anchor set makes
# a literally answering sentence fail the coverage floor, which is what hid the
# supported Q06/Q08 answers. Removing them changes no floor and keeps every
# clinical anchor required.
_V2_QUESTION_FRAME_RE = re.compile(
    r"本文|文中|文内|全文|原文|该文|本共识|本指南"
    r"|提到|提及|说到|写到|讲到"
    r"|被归为|归为"
    r"|哪[一二三四五六七八九十两三几]?[类种个些]"
)


_V2_CARDINAL_NUMERALS = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}
_V2_CARDINAL_CLASSIFIERS = "种个类项条"
# An explicit cardinal request ("哪两种途径", "分为哪三个级别") names how many
# items the answer must contain. `哪几种` is deliberately excluded: it asks an
# indefinite count and constrains nothing.
_V2_CARDINAL_REQUEST_RE = re.compile(
    r"哪\s*([一二两三四五六七八九十]|\d{1,2})\s*[" + _V2_CARDINAL_CLASSIFIERS + r"]"
)


def _v2_requested_cardinal(unit_text: str) -> int | None:
    """How many items this question unit explicitly asks for, if it does."""

    match = _V2_CARDINAL_REQUEST_RE.search(canonicalize_extractive_text(unit_text))
    if not match:
        return None
    token = match.group(1)
    value = int(token) if token.isdigit() else _V2_CARDINAL_NUMERALS.get(token, 0)
    # `哪一种` asks which single item applies; only a multi-item request can be
    # answered incompletely in the way this guard exists to catch.
    return value if value >= 2 else None


def _v2_quote_states_requested_cardinal(quote: str, cardinal: int) -> bool:
    """Does the exact quote itself state the requested count?

    A source paragraph that genuinely answers "哪两种途径" says so
    ("可经两种途径即局部浸润及血行播散"). A topically adjacent paragraph that
    describes only one of the routes does not, and must not be accepted as a
    complete `direct` answer.
    """

    normalized = canonicalize_extractive_text(quote)
    forms = {str(cardinal)} | {
        token for token, value in _V2_CARDINAL_NUMERALS.items() if value == cardinal
    }
    pattern = (
        r"(?:"
        + "|".join(re.escape(form) for form in sorted(forms))
        + r")\s*["
        + _V2_CARDINAL_CLASSIFIERS
        + r"]"
    )
    return re.search(pattern, normalized) is not None


def _v2_span_scoring_text(text: str) -> str:
    """Question-unit text reduced to its clinical content for span scoring."""

    stripped = _V2_QUESTION_FRAME_RE.sub(" ", canonicalize_extractive_text(text))
    normalized = re.sub(r"\s+", " ", stripped).strip()
    return normalized or canonicalize_extractive_text(text)


def _v2_split_compound_respective_unit(unit: str) -> list[str] | None:
    """Split one high-confidence `X 的 A 和 B 分别 …` request into two units."""

    stripped = unit.strip()
    match = _V2_COMPOUND_RESPECTIVE_RE.match(stripped)
    if not match:
        return None
    subject = canonicalize_extractive_text(match.group("x"))
    first = canonicalize_extractive_text(match.group("a"))
    second = canonicalize_extractive_text(match.group("b"))
    predicate = match.group("predicate")
    if not subject or not first or not second:
        return None
    for part in (first, second):
        if _V2_UNIT_PUNCTUATION_RE.search(part):
            return None
        if "和" in part or "以及" in part or "分别" in part:
            return None
    # Rebuild from the user's own wording so the generated units keep the
    # original subject spelling and spacing; only the shared predicate is
    # copied to both.
    prefix = stripped[: match.start("a")]
    return [
        canonicalize_extractive_text(f"{prefix}{first}{predicate}"),
        canonicalize_extractive_text(f"{prefix}{second}{predicate}"),
    ]


def _v2_question_unitization(question: str) -> dict[str, Any]:
    """Frozen unitization result: every requested unit or a host clarification."""

    normalized = _v2_grounding_query(question)
    segments: list[str] = []
    for segment in re.split(r"[？?；;。]+", normalized):
        for item in re.split(r"(?:并|同时|另外)(?:请)?说明", segment):
            unit = item.strip(" ，,")
            if unit and unit not in segments:
                segments.append(unit)
    if not segments and normalized:
        segments = [normalized]

    texts: list[str] = []
    for segment in segments:
        if "分别" in segment:
            split = _v2_split_compound_respective_unit(segment)
            if split is None:
                return {
                    "status": "needs_clarification",
                    "units": [],
                    "reason": "ambiguous_compound_question",
                }
            for unit in split:
                if unit not in texts:
                    texts.append(unit)
            continue
        if segment not in texts:
            texts.append(segment)
    return {
        "status": "ready",
        "units": [
            {"question_unit_id": f"q{index}", "text": text}
            for index, text in enumerate(texts, start=1)
        ],
        "reason": "",
    }


def _v2_question_units(question: str) -> list[str]:
    unitization = _v2_question_unitization(question)
    units = [item["text"] for item in unitization["units"]]
    if units:
        return units
    normalized = _v2_grounding_query(question)
    return [normalized] if normalized else []


def _v2_question_unit_records(question: str) -> list[dict[str, str]]:
    unitization = _v2_question_unitization(question)
    if unitization["units"]:
        return [dict(item) for item in unitization["units"]]
    return [
        {"question_unit_id": f"q{index}", "text": text}
        for index, text in enumerate(_v2_question_units(question), start=1)
    ]


def _v2_effective_question_unit_records(
    question: str,
    question_units: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    if question_units is None:
        return _v2_question_unit_records(question)
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in question_units:
        unit_id = str((item or {}).get("question_unit_id") or "").strip()
        text = canonicalize_extractive_text((item or {}).get("text"))
        if not unit_id or not text or unit_id in seen:
            raise ValueError("invalid_question_units")
        seen.add(unit_id)
        normalized.append({"question_unit_id": unit_id, "text": text})
    if not normalized:
        raise ValueError("invalid_question_units")
    return normalized


def _extractive_quote_spans(
    question: str,
    candidate: dict[str, Any],
    *,
    limit: int = 3,
) -> list[str]:
    raw_text = unicodedata.normalize(
        "NFC",
        str(candidate.get("text") or "")[:1600],
    )
    text = canonicalize_extractive_text(raw_text)
    if not text:
        return []
    pieces = [
        canonicalize_extractive_text(piece)
        for piece in re.split(r"(?<=[。！？；])|\n+", raw_text)
        if canonicalize_extractive_text(piece)
    ]
    # Table chunks often contain one long HTML row with no sentence
    # punctuation. Individual plain-text cells remain exact substrings of the
    # candidate and are safe claim/evidence-token sources.
    table_cell_context: dict[str, str] = {}
    for row_match in re.finditer(
        r"<tr\b[^>]*>(.*?)</tr>",
        raw_text,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        row_html = row_match.group(1)
        row_context = canonicalize_extractive_text(
            re.sub(r"<[^>]+>", " ", row_html)
        )
        for cell_match in re.finditer(
            r"<t[dh]\b[^>]*>(.*?)</t[dh]>",
            row_html,
            flags=re.IGNORECASE | re.DOTALL,
        ):
            if "<" in cell_match.group(1):
                continue
            cell = canonicalize_extractive_text(cell_match.group(1))
            if not cell:
                continue
            pieces.append(cell)
            table_cell_context[cell] = row_context or cell
    if len(text) <= 800:
        pieces.append(text)

    variants: list[str] = []
    seen: set[str] = set()
    variant_score_context: dict[str, str] = {}
    for piece in pieces:
        if not (8 <= len(piece) <= 800):
            continue
        if "<" in piece or ">" in piece:
            continue
        trimmed = re.sub(
            r"^(?:(?:#+\s*)|(?:\$\s*\\textcircled\{\d+\}\s*\$\s*)|"
            r"(?:[①-⑳]\s*)|(?:\d+(?:\.\d+){1,}\s*)|(?:[|│]\s*))+",
            "",
            piece,
        ).strip()
        for value in (piece, trimmed):
            if not value:
                continue
            for variant in (
                value,
                value[:-1].rstrip() if value[-1:] in "。！？；" else "",
            ):
                if (
                    variant
                    and variant not in seen
                    and variant in text
                    and 8 <= len(variant) <= 800
                ):
                    seen.add(variant)
                    variants.append(variant)
                    variant_score_context[variant] = table_cell_context.get(
                        piece,
                        piece,
                    )
    if not variants:
        return []

    analyses = [
        analyze_source_grounding_text(_v2_span_scoring_text(unit))
        for unit in _v2_question_units(question)
    ]
    ranked: list[tuple[float, float, int, bool, int, int, str]] = []
    title = str(candidate.get("doc_title") or "")
    for index, span in enumerate(variants):
        span_context = variant_score_context.get(span, span)
        admitted: list[tuple[float, dict[str, Any]]] = []
        for analysis in analyses:
            # The span's own grounding decides the order; the document title
            # may only widen admission (a source sentence is allowed to use a
            # document-local abbreviation). Scoring the title into every span
            # made all spans of one candidate tie on coverage, after which the
            # shortest — not the answering — sentence won.
            self_details = score_source_grounding_text(
                analysis,
                span_context,
                coverage_floor=0.50,
            )
            scoped_details = score_source_grounding_text(
                analysis,
                f"{title}\n{span_context}",
                coverage_floor=0.50,
            )
            if bool(self_details.get("admitted")) or bool(
                scoped_details.get("admitted")
            ):
                admitted.append(
                    (float(self_details.get("coverage") or 0.0), scoped_details)
                )
        if not admitted:
            continue
        self_coverage, details = max(
            admitted,
            key=lambda item: (
                item[0],
                float(item[1].get("coverage") or 0.0),
                len(item[1].get("matched_anchors") or []),
                bool(item[1].get("exact_phrase")),
            ),
        )
        ranked.append(
            (
                self_coverage,
                float(details.get("coverage") or 0.0),
                len(details.get("matched_anchors") or []),
                bool(details.get("exact_phrase")),
                -len(span),
                -index,
                span,
            )
        )
    ranked.sort(reverse=True)
    return [row[-1] for row in ranked[:limit]]


def _v2_fallback_used(meta: dict[str, Any]) -> bool:
    if meta.get("validation_error"):
        return True
    return any(
        str(item.get("name") or "") in {"schema_fallback", "remote_call_fallback"}
        for item in (meta.get("tool_calls") or [])
        if isinstance(item, dict)
    )


def _v2_question_unit_limit(question: str) -> int:
    """Bound output claims by user question units, not by candidate count."""

    return max(1, min(len(_v2_question_units(question)), 6))


def _v2_quote_supports_question_unit(
    unit_text: str,
    exact_quote: str,
    *,
    source_context: str = "",
) -> bool:
    analysis = analyze_source_grounding_text(_v2_span_scoring_text(unit_text))
    quote_details = score_source_grounding_text(
        analysis,
        exact_quote,
        coverage_floor=0.50,
    )
    query_anchors = {
        term.primary for term in analysis.terms if term.clinical_anchor
    }
    distinctive_anchors = {
        term.primary
        for term in analysis.terms
        if term.clinical_anchor
        and float(term.weight) >= 3.0
        and not str(term.primary).isdigit()
    }

    def passes_anchor_floor(details: dict[str, Any]) -> bool:
        if not bool(details.get("admitted")):
            return False
        matched_anchors = {
            term.primary for term in details.get("matched_anchors") or []
        }
        return (
            len(matched_anchors) >= min(2, max(1, len(query_anchors)))
            and len(matched_anchors & distinctive_anchors)
            >= min(2, len(distinctive_anchors))
        )

    if passes_anchor_floor(quote_details):
        return True

    # A source title may establish the scoped clinical entity while the exact
    # extractive quote uses a document-local abbreviation (for example, ICA).
    # It may not supply the whole answer or conceal a different user entity:
    # the quote itself must still match the question, and the source context
    # must add at least one distinctive clinical anchor.
    context = canonicalize_extractive_text(source_context)
    if not context:
        return False
    contextual_details = score_source_grounding_text(
        analysis,
        f"{context}\n{exact_quote}",
        coverage_floor=0.50,
    )
    if not passes_anchor_floor(contextual_details):
        return False
    quote_matched_anchors = {
        term.primary for term in quote_details.get("matched_anchors") or []
    }
    contextual_matched_anchors = {
        term.primary for term in contextual_details.get("matched_anchors") or []
    }
    context_added_distinctive = (
        contextual_matched_anchors - quote_matched_anchors
    ) & distinctive_anchors
    return bool(quote_matched_anchors) and bool(context_added_distinctive)


def _v2_constrained_response_schema(
    candidates: list[dict[str, Any]],
    *,
    question: str,
    question_units: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    unit_records = _v2_effective_question_unit_records(
        question,
        question_units,
    )
    unit_ids = [item["question_unit_id"] for item in unit_records]
    unit_texts = [item["text"] for item in unit_records]
    candidate_ids: list[str] = []
    exact_spans: list[str] = []
    for candidate in candidates:
        candidate_id = str(candidate.get("candidate_id") or "").strip()
        if not candidate_id:
            continue
        candidate_ids.append(candidate_id)
        for span in candidate.get("extractive_spans") or []:
            exact_span = str(span or "").strip()
            if exact_span and exact_span not in exact_spans:
                exact_spans.append(exact_span)

    candidate_id_schema = (
        {"type": "string", "enum": candidate_ids}
        if candidate_ids
        else {"type": "string"}
    )
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "contract_version",
            "decision_status",
            "answerability",
            "resolved_claims",
            "unresolved_claims",
            "clarifying_question",
        ],
        "properties": {
            "contract_version": {
                "type": "string",
                "enum": ["default_agent_kb_decision_v2"],
            },
            "decision_status": {"type": "string", "enum": ["ok"]},
            "answerability": {
                "type": "string",
                "enum": [
                    "direct",
                    "partial",
                    "none",
                    "needs_clarification",
                    "conflict",
                ],
            },
            "resolved_claims": {
                "type": "array",
                "maxItems": len(unit_records),
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["question_unit_id", "supports"],
                    "properties": {
                        "question_unit_id": {
                            "type": "string",
                            "enum": unit_ids,
                        },
                        "supports": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 1,
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["candidate_id", "exact_quote"],
                                "properties": {
                                    "candidate_id": candidate_id_schema,
                                    "exact_quote": (
                                        {"type": "string", "enum": exact_spans}
                                        if exact_spans
                                        else {"type": "string"}
                                    ),
                                },
                            },
                        },
                    },
                },
            },
            "unresolved_claims": {
                "type": "array",
                "maxItems": len(unit_records),
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["question_unit_id", "text", "reason"],
                    "properties": {
                        "question_unit_id": {
                            "type": "string",
                            "enum": unit_ids,
                        },
                        "text": {
                            "type": "string",
                            "enum": unit_texts,
                        },
                        "reason": {
                            "type": "string",
                            "enum": [
                                "not_found",
                                "needs_clarification",
                                "conflict",
                            ],
                        },
                    },
                },
            },
            "clarifying_question": {"type": "string"},
        },
    }


def _v2_decision_error(
    status: Literal["schema_invalid", "model_error", "contract_invalid"],
    *,
    meta: dict[str, Any],
    duration_ms: int,
    error_kind: str,
) -> dict[str, Any]:
    llm_mode = str(meta.get("llm_mode") or "error")
    if llm_mode not in {"remote", "mock", "remote_fallback", "error"}:
        llm_mode = "error"
    return DefaultAgentKbDecisionV2(
        contract_version="default_agent_kb_decision_v2",
        decision_status=status,
        answerability=None,
        audit=DefaultAgentKbDecisionAuditV2(
            model_name=str(meta.get("model_name") or ""),
            model_id=str(meta.get("model_id") or "").strip() or None,
            prompt_hash=str(meta.get("prompt_hash") or ""),
            llm_mode=llm_mode,
            validation_status=status,
            validation_error_kind=error_kind,
            fallback_used=_v2_fallback_used(meta),
            duration_ms=duration_ms,
        ),
    ).model_dump()


def _loads(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return fallback


def _candidate_id(prefix: str, value: Any) -> str:
    identity = (
        value
        if isinstance(value, str)
        else json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
    )
    digest = hashlib.sha256(f"{prefix}:{identity}".encode("utf-8")).hexdigest()[:32]
    return f"rag_{prefix}_{digest}"


def _normalize_hit(hit: dict[str, Any], *, tier: EvidenceTier) -> dict[str, Any]:
    chunk_id = str(hit.get("chunk_id") or hit.get("source_chunk_id") or "").strip()
    prefix = "approved" if tier == "approved_knowledge" else "source"
    exact_evidence_scope = (
        dict(hit.get("exact_evidence_scope") or {})
        if isinstance(hit.get("exact_evidence_scope"), dict)
        else {}
    )
    child_identity = (
        dict(hit.get("child_identity") or {})
        if isinstance(hit.get("child_identity"), dict)
        else {}
    )
    source_identity = (
        dict(hit.get("source_identity") or {})
        if isinstance(hit.get("source_identity"), dict)
        else {}
    )
    if isinstance(source_identity.get("exact_evidence_scope"), dict):
        source_identity["exact_evidence_scope"] = dict(
            source_identity["exact_evidence_scope"]
        )
    # A child id alone is not a retrieval identity: deterministic child ids can
    # survive a projection replacement.  Keep the gateway's exact lifecycle
    # scope in the model-facing candidate id so one support can only select the
    # precise child that the authorized request retrieved.
    candidate_identity: Any = chunk_id or json.dumps(hit, sort_keys=True, default=str)
    if chunk_id and exact_evidence_scope:
        candidate_identity = {
            "child_id": chunk_id,
            "exact_evidence_scope": exact_evidence_scope,
        }
    return {
        "candidate_id": _candidate_id(prefix, candidate_identity),
        "evidence_tier": tier,
        "review_status": "approved" if tier == "approved_knowledge" else "source_only",
        "chunk_id": chunk_id,
        "child_id": hit.get("child_id") or chunk_id,
        "child_identity": child_identity,
        "source_identity": source_identity,
        "exact_evidence_scope": exact_evidence_scope,
        "retrieval_tier": hit.get("retrieval_tier"),
        "source_scope": hit.get("source_scope"),
        "source_chunk_id": hit.get("source_chunk_id") or chunk_id,
        "ref_id": hit.get("ref_id"),
        "doc_id": hit.get("doc_id"),
        "doc_title": str(hit.get("doc_title") or "").strip(),
        "version_id": hit.get("version_id"),
        # Legacy approved candidates have no projected version; their only
        # owner identity is the collection they were built from.
        "collection_id": hit.get("collection_id"),
        "item_id": hit.get("item_id"),
        "run_id": hit.get("run_id"),
        "parse_run_id": hit.get("parse_run_id") or hit.get("run_id"),
        "projection_id": hit.get("projection_id"),
        "semantic_parent_id": hit.get("semantic_parent_id"),
        "child_order_in_parent": hit.get("child_order_in_parent"),
        "source_unit_id": hit.get("source_unit_id"),
        "evidence_text_hash": hit.get("evidence_text_hash"),
        "file_id": hit.get("file_id"),
        "page_no": hit.get("page_no"),
        "paragraph_id": hit.get("paragraph_id"),
        "source_type": hit.get("source_type") or (
            "table" if str(hit.get("paragraph_id") or "").startswith("table:") else "paragraph"
        ),
        # Candidate records are host-side evidence snapshots.  The model sees
        # only bounded extractive spans below, so preserve the gateway text
        # byte-for-byte here instead of breaking its evidence_text_hash.
        "text": str(hit.get("text") or hit.get("chunk_text") or ""),
        "source_refs": list(hit.get("source_refs") or []),
        "retrieval_scores": {
            "lexical": float(hit.get("_lexical_score") or 0.0),
            "semantic": float(hit.get("_semantic_score") or 0.0),
            "rrf": float(hit.get("_rrf_score") or 0.0),
            "hybrid": float(hit.get("retrieval_score") or 0.0),
        },
        "retrieval_mode": hit.get("_retrieval_mode"),
        "exact_clause_anchor": bool(hit.get("exact_clause_anchor")),
        "matched_clause_reference": hit.get("matched_clause_reference"),
    }


def _is_raw_structural_candidate(candidate: dict[str, Any]) -> bool:
    """Identify raw table/figure projections that prose RAG must not consume."""
    if str(candidate.get("evidence_tier") or "") != "source_document":
        return False
    return (
        str(candidate.get("paragraph_id") or "").startswith(("table:", "figure:"))
        or str(candidate.get("source_type") or "")
        in {"table", "table_row", "table_cell", "figure", "flowchart", "chart", "diagram"}
    )


def _hydrate_approved_source_refs(conn: Any, candidates: list[dict[str, Any]]) -> None:
    wanted = {
        projection_asset_id(str(candidate.get("chunk_id") or ""))
        for candidate in candidates
        if candidate.get("evidence_tier") == "approved_knowledge" and candidate.get("chunk_id")
    }
    if not wanted:
        return
    rows = fetch_all(
        conn,
        """SELECT projection_asset_id,metadata_json
           FROM document_projection_assets
           WHERE projection_asset_id = ANY(%s)""",
        (list(wanted),),
    )
    metadata_by_id = {
        str(row.get("projection_asset_id") or ""): _loads(row.get("metadata_json"), {})
        for row in rows
    }
    for candidate in candidates:
        if candidate.get("evidence_tier") != "approved_knowledge":
            continue
        asset_id = projection_asset_id(str(candidate.get("chunk_id") or ""))
        if asset_id not in metadata_by_id:
            # A legacy collection candidate has no projection asset; it already
            # carries its own refs/item_id and must not be blanked.
            continue
        metadata = metadata_by_id[asset_id]
        candidate["source_refs"] = [
            ref for ref in metadata.get("source_refs") or [] if isinstance(ref, dict)
        ]
        candidate["item_id"] = metadata.get("item_id")


def _legacy_approved_candidates(conn: Any, collection_id: str, query: str, limit: int) -> list[dict[str, Any]]:
    if not collection_id:
        return []
    output: list[dict[str, Any]] = []
    for item in build_approved_source_grounding_candidates(conn, collection_id, query=query, limit=limit):
        refs = [ref for ref in item.get("source_refs") or [] if isinstance(ref, dict)]
        first = refs[0] if refs else {}
        text = "\n\n".join(
            value
            for value in [
                str(item.get("claim_text") or "").strip(),
                str(first.get("quote_text") or "").strip(),
            ]
            if value
        )
        output.append(
            {
                "chunk_id": f"legacy:{item.get('item_id')}",
                "collection_id": collection_id,
                "doc_title": "",
                "page_no": first.get("page_no"),
                "paragraph_id": first.get("paragraph_id") or first.get("source_chunk_id"),
                "text": text,
                "item_id": item.get("item_id"),
                "source_refs": refs,
                "source_type": "table" if first.get("table_id") else "paragraph",
                "retrieval_score": float(item.get("grounding_score") or 0.0) / 100.0,
            }
        )
    return output


def _dedupe_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_exact_source: set[tuple[str, str]] = set()
    for candidate in candidates:
        candidate_id = str(candidate.get("candidate_id") or "")
        if not candidate_id or candidate_id in seen_ids:
            continue
        if candidate.get("evidence_tier") == "source_document":
            file_id = str(candidate.get("file_id") or "").strip()
            normalized = re.sub(r"\s+", "", str(candidate.get("text") or "")).lower()
            exact_key = (file_id, hashlib.sha256(normalized.encode("utf-8")).hexdigest())
            if file_id and exact_key in seen_exact_source:
                continue
            if file_id:
                seen_exact_source.add(exact_key)
        seen_ids.add(candidate_id)
        output.append(candidate)
    return output


def _gateway_kb_candidates(
    conn: Any,
    *,
    query: str,
    scope: dict[str, Any],
    authorization_context: AuthorizationContext | None,
    candidate_budget: int,
    context_token_budget: int = 3200,
    deadline_monotonic: float | None = None,
    query_vector: list[float] | None = None,
    query_embedding_status: str | None = None,
    semantic_enabled: bool = True,
) -> tuple[list[dict[str, Any]], RetrievedContextBundle | None]:
    doc_ids = list(
        dict.fromkeys(
            str(value)
            for value in [
                *(scope.get("ordinary_kb_doc_ids") or []),
                *(scope.get("distilled_kb_doc_ids") or []),
            ]
            if str(value or "").strip()
        )
    )
    source_run_ids = list(
        dict.fromkeys(
            str(value).strip()
            for value in (scope.get("document_source_run_ids") or [])
            if str(value or "").strip()
        )
    )
    if not doc_ids and not source_run_ids:
        return [], None
    if authorization_context is None:
        raise ValueError("document_retrieval_authorization_required")
    bundle = search_documents(
        conn,
        query=query,
        authorization_context=authorization_context,
        requested_scope=RequestedScope(
            requested_doc_ids=tuple(doc_ids),
            document_source_run_ids=tuple(source_run_ids),
        ),
        candidate_budget=candidate_budget,
        context_token_budget=context_token_budget,
        deadline_monotonic=deadline_monotonic,
        query_vector=query_vector,
        query_embedding_status=query_embedding_status,
        semantic_enabled=semantic_enabled,
    )
    return list(bundle.candidates), bundle


def retrieve_dual_layer_candidates(
    conn: Any,
    *,
    query: str,
    scope: dict[str, Any],
    collection_id: str = "",
    top_k: int = 12,
    rerank_fn: Callable[..., list[dict[str, Any]]] = rerank,
    authorization_context: AuthorizationContext | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ordinary_ids = list(scope.get("ordinary_kb_doc_ids") or [])
    distilled_ids = list(scope.get("distilled_kb_doc_ids") or [])
    source_run_ids = list(scope.get("document_source_run_ids") or [])
    candidate_limit = max(top_k, 12)

    kb_hits, gateway_bundle = _gateway_kb_candidates(
        conn,
        query=query,
        scope=scope,
        authorization_context=authorization_context,
        candidate_budget=ANSWERABILITY_V2_SOURCE_CANDIDATE_POOL_LIMIT,
    )
    approved_hits = [
        hit for hit in kb_hits
        if str(hit.get("retrieval_tier") or "") in {"approved_derived", "seed"}
    ]
    source_hits = [
        hit for hit in kb_hits
        if str(hit.get("retrieval_tier") or "") == "document_source"
    ]
    ordinary_hits = [
        hit for hit in kb_hits
        if hit not in approved_hits and hit not in source_hits
    ]
    source_meta = (
        ((gateway_bundle.trace.get("provider") or {}).get("document_source") or {})
        if gateway_bundle
        else {}
    )

    candidates = [
        *(_normalize_hit(hit, tier="approved_knowledge") for hit in approved_hits),
        *(_normalize_hit(hit, tier="source_document") for hit in ordinary_hits),
        *(_normalize_hit(hit, tier="source_document") for hit in source_hits),
    ]
    if scope.get("exclude_raw_structural_candidates"):
        candidates = [candidate for candidate in candidates if not _is_raw_structural_candidate(candidate)]
    _hydrate_approved_source_refs(conn, candidates)
    candidates = _dedupe_candidates(candidates)
    reranked = rerank_fn(
        query,
        candidates,
        top_k=max(1, int(top_k)),
        text_key="text",
        score_key="_rerank_score",
    )
    reranker_applied = bool(reranked) and all("_rerank_score" in candidate for candidate in reranked)
    for candidate in reranked:
        candidate["retrieval_scores"]["reranker"] = float(candidate.get("_rerank_score") or 0.0)
    kb_modes = {
        str(candidate.get("retrieval_mode") or "")
        for candidate in reranked
        if candidate.get("retrieval_mode")
    }
    has_semantic_hit = any(
        float((candidate.get("retrieval_scores") or {}).get("semantic") or 0.0) != 0.0
        for candidate in reranked
    )
    retrieval_mode = (
        "hybrid"
        if source_meta.get("retrieval_mode") == "hybrid" or "hybrid" in kb_modes or has_semantic_hit
        else "lexical_only"
    )
    return reranked, {
        "retrieval_mode": retrieval_mode,
        "reranker_applied": reranker_applied,
        "source_embedding_status": source_meta.get("embedding_status"),
        "retrieval_contract_version": (
            gateway_bundle.trace.get("retrieval_contract_version") if gateway_bundle else None
        ),
        "authorization_scope_hash": (
            gateway_bundle.trace.get("authorization_scope_hash") if gateway_bundle else None
        ),
        "retrieval_receipt": gateway_bundle.receipt if gateway_bundle else None,
        "parent_context_count": (
            len(gateway_bundle.parent_contexts) if gateway_bundle else 0
        ),
        "context_truncated": bool(
            gateway_bundle.trace.get("context_truncated") if gateway_bundle else False
        ),
        "explicit_clause_references": (
            list(gateway_bundle.trace.get("explicit_clause_references") or [])
            if gateway_bundle
            else []
        ),
        "explicit_clause_anchor_count": (
            int(gateway_bundle.trace.get("explicit_clause_anchor_count") or 0)
            if gateway_bundle
            else 0
        ),
        "limitations": list(gateway_bundle.limitations) if gateway_bundle else [],
        "candidate_counts": {
            "approved": len(approved_hits),
            "ordinary_source": len(ordinary_hits),
            "document_source": len(source_hits),
        },
    }


def _v2_candidate_dedupe_key(candidate: dict[str, Any]) -> tuple[str, str]:
    source_key = str(
        candidate.get("source_chunk_id")
        or candidate.get("chunk_id")
        or candidate.get("candidate_id")
        or ""
    )
    document_key = str(
        candidate.get("doc_id")
        or candidate.get("run_id")
        or candidate.get("file_id")
        or ""
    )
    return source_key, document_key


def _grounding_aware_hybrid_order(
    query: str,
    candidates: list[dict[str, Any]],
    top_k: int,
) -> list[dict[str, Any]]:
    """Reorder one hybrid result set without issuing another retrieval."""

    analysis = analyze_source_grounding_text(query)
    if len([term for term in analysis.terms if term.clinical_anchor]) < 2:
        return candidates[:top_k]

    ranked: list[tuple[bool, float, int, bool, float, str, dict[str, Any]]] = []
    for candidate in candidates:
        details = score_source_grounding_text(
            analysis,
            f"{candidate.get('doc_title') or ''}\n{candidate.get('text') or ''}",
            coverage_floor=0.50,
        )
        ranked.append(
            (
                bool(details.get("admitted")),
                float(details.get("coverage") or 0.0),
                len(details.get("matched_anchors") or []),
                bool(details.get("exact_phrase")),
                float(candidate.get("retrieval_score") or 0.0),
                str(candidate.get("chunk_id") or ""),
                candidate,
            )
        )
    if not any(row[0] for row in ranked):
        return candidates[:top_k]
    ranked.sort(
        key=lambda row: (
            not row[0],
            -row[1],
            -row[2],
            not row[3],
            -row[4],
            row[5],
        )
    )
    output: list[dict[str, Any]] = []
    for admitted, coverage, anchor_count, exact_phrase, hybrid_score, _chunk_id, candidate in ranked[:top_k]:
        item = dict(candidate)
        item["_hybrid_score_before_grounding"] = hybrid_score
        if admitted:
            item["_grounding_score"] = min(
                1.0,
                coverage
                + min(anchor_count, 4) * 0.03
                + (0.03 if exact_phrase else 0.0),
            )
            item["retrieval_score"] = item["_grounding_score"]
        output.append(item)
    return output


def assemble_fast_candidate_pool(
    buckets: dict[str, list[dict[str, Any]]],
    *,
    limit: int = 12,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """Round-robin source buckets without comparing cross-source raw scores."""

    ordered_bucket_names = ("approved_knowledge", "ordinary_kb", "document_source")
    bucket_pool_limits = {
        "approved_knowledge": ANSWERABILITY_V2_MODEL_CANDIDATE_LIMIT,
        "ordinary_kb": ANSWERABILITY_V2_MODEL_CANDIDATE_LIMIT,
        # Source-only raw evidence keeps a deeper pool; the fast/model slice
        # below still stops at 12.
        "document_source": ANSWERABILITY_V2_SOURCE_CANDIDATE_POOL_LIMIT,
    }
    bounded_buckets = {
        name: list(buckets.get(name) or [])[: bucket_pool_limits[name]]
        for name in ordered_bucket_names
    }
    full_pool: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    rank = 0
    while any(rank < len(bounded_buckets[name]) for name in ordered_bucket_names):
        for name in ordered_bucket_names:
            items = bounded_buckets[name]
            if rank >= len(items):
                continue
            candidate = items[rank]
            dedupe_key = _v2_candidate_dedupe_key(candidate)
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            full_pool.append(candidate)
        rank += 1
    fast_pool = full_pool[
        : max(1, min(int(limit), ANSWERABILITY_V2_MODEL_CANDIDATE_LIMIT))
    ]
    return fast_pool, full_pool, max(0, len(full_pool) - len(fast_pool))


def _run_retrieval_adapter_with_deadline(
    conn: Any,
    *,
    deadline_monotonic: float,
    call: Callable[[], Any],
    fallback: Any,
) -> tuple[Any, bool]:
    """Run one synchronous adapter with bounded Qdrant and cancellable PG I/O."""

    remaining_seconds = float(deadline_monotonic) - time.monotonic()
    if remaining_seconds <= 0:
        return fallback, True

    cancel_safe = getattr(conn, "cancel_safe", None)
    cancel = getattr(conn, "cancel", None)
    timer: threading.Timer | None = None
    if callable(cancel_safe) or callable(cancel):
        def _cancel_pg() -> None:
            try:
                if callable(cancel_safe):
                    try:
                        cancel_safe(timeout=0.5)
                    except TypeError:
                        cancel_safe()
                elif callable(cancel):
                    cancel()
            except Exception:
                pass

        timer = threading.Timer(remaining_seconds, _cancel_pg)
        timer.daemon = True
        timer.start()
    try:
        transaction = getattr(conn, "transaction", None)
        if callable(transaction):
            with transaction():
                execute = getattr(conn, "execute", None)
                previous_statement_timeout = ""
                if callable(execute):
                    previous_row = execute("SHOW statement_timeout").fetchone()
                    if isinstance(previous_row, dict):
                        previous_statement_timeout = str(
                            next(iter(previous_row.values()), "")
                        )
                    elif isinstance(previous_row, (list, tuple)) and previous_row:
                        previous_statement_timeout = str(previous_row[0])
                    execute(
                        "SELECT set_config('statement_timeout', %s, true)",
                        (f"{max(1, int(remaining_seconds * 1000))}ms",),
                    )
                result = call()
                if callable(execute) and previous_statement_timeout:
                    execute(
                        "SELECT set_config('statement_timeout', %s, true)",
                        (previous_statement_timeout,),
                    )
        else:
            result = call()
    except Exception as exc:
        timed_out = (
            time.monotonic() >= deadline_monotonic
            or type(exc).__name__ in {"QueryCanceled", "OperationalError"}
        )
        if timed_out:
            return fallback, True
        raise
    finally:
        if timer is not None:
            timer.cancel()
    return result, time.monotonic() >= deadline_monotonic


def retrieve_dual_layer_candidates_v2(
    conn: Any,
    *,
    query: str,
    scope: dict[str, Any],
    collection_id: str = "",
    top_k: int = 12,
    embedding_timeout_budget_seconds: float | None = None,
    retrieval_deadline_budget_seconds: float | None = None,
    semantic_enabled: bool = True,
    context_token_budget: int = 3200,
    authorization_context: AuthorizationContext | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    retrieval_started = time.monotonic()
    ordinary_ids = list(scope.get("ordinary_kb_doc_ids") or [])
    distilled_ids = list(scope.get("distilled_kb_doc_ids") or [])
    source_run_ids = list(scope.get("document_source_run_ids") or [])
    candidate_limit = ANSWERABILITY_V2_MODEL_CANDIDATE_LIMIT
    source_candidate_limit = ANSWERABILITY_V2_SOURCE_CANDIDATE_POOL_LIMIT
    settings = get_settings()
    configured_retrieval_deadline_seconds = float(
        getattr(
            settings,
            "default_agent_kb_retrieval_deadline_seconds",
            ANSWERABILITY_V2_RETRIEVAL_DEADLINE_SECONDS,
        )
    )
    retrieval_deadline_seconds = min(
        configured_retrieval_deadline_seconds,
        ANSWERABILITY_V2_RETRIEVAL_DEADLINE_SECONDS,
        *(
            [float(retrieval_deadline_budget_seconds)]
            if retrieval_deadline_budget_seconds is not None
            else []
        ),
    )
    configured_query_embedding_timeout_seconds = float(
        getattr(
            settings,
            "default_agent_kb_query_embedding_timeout_seconds",
            ANSWERABILITY_V2_QUERY_EMBEDDING_TIMEOUT_SECONDS,
        )
    )
    query_embedding_timeout_seconds = min(
        float(settings.embedding_timeout_seconds),
        configured_query_embedding_timeout_seconds,
        retrieval_deadline_seconds,
        *(
            [float(embedding_timeout_budget_seconds)]
            if embedding_timeout_budget_seconds is not None
            else []
        ),
    )

    def _deadline_exceeded() -> bool:
        return (
            time.monotonic() - retrieval_started
        ) >= retrieval_deadline_seconds
    retrieval_deadline_monotonic = retrieval_started + retrieval_deadline_seconds

    if semantic_enabled:
        embedding_started = time.monotonic()
        shared_vectors, shared_embedding_status = embed_texts_with_status(
            [str(query).strip()],
            model=settings.embedding_model_name,
            timeout=query_embedding_timeout_seconds,
        )
        shared_query_vector = (
            shared_vectors[0]
            if shared_embedding_status == "remote_ok"
            and len(shared_vectors) == 1
            and len(shared_vectors[0]) == int(settings.embedding_dim)
            else None
        )
        query_embedding_ms = int((time.monotonic() - embedding_started) * 1000)
        semantic_degraded = shared_query_vector is None
        if shared_embedding_status != "remote_ok":
            semantic_degradation_reason = (
                f"query_embedding_{shared_embedding_status}"
            )
        elif shared_query_vector is None:
            semantic_degradation_reason = "query_embedding_dimension_mismatch"
        else:
            semantic_degradation_reason = ""
    else:
        shared_query_vector = None
        shared_embedding_status = "skipped_supplemental_lexical"
        query_embedding_ms = 0
        semantic_degraded = False
        semantic_degradation_reason = ""

    ordinary_started = time.monotonic()
    ordinary_timed_out = False
    gateway_bundle: RetrievedContextBundle | None = None
    if (ordinary_ids or distilled_ids or source_run_ids) and not _deadline_exceeded():
        gateway_result, ordinary_timed_out = _run_retrieval_adapter_with_deadline(
            conn,
            deadline_monotonic=retrieval_deadline_monotonic,
            call=lambda: _gateway_kb_candidates(
                conn,
                query=query,
                scope=scope,
                authorization_context=authorization_context,
                candidate_budget=ANSWERABILITY_V2_SOURCE_CANDIDATE_POOL_LIMIT,
                context_token_budget=context_token_budget,
                deadline_monotonic=retrieval_deadline_monotonic,
                query_vector=shared_query_vector,
                query_embedding_status=shared_embedding_status,
                semantic_enabled=semantic_enabled,
            ),
            fallback=([], None),
        )
        kb_hits, gateway_bundle = gateway_result
        approved_hits = [
            hit for hit in kb_hits
            if str(hit.get("retrieval_tier") or "") in {"approved_derived", "seed"}
        ]
        source_hits = [
            hit for hit in kb_hits
            if str(hit.get("retrieval_tier") or "") == "document_source"
        ]
        ordinary_hits = [
            hit for hit in kb_hits
            if hit not in approved_hits and hit not in source_hits
        ]
    else:
        ordinary_hits = []
        approved_hits = []
        source_hits = []
    ordinary_ms = int((time.monotonic() - ordinary_started) * 1000)
    approved_started = time.monotonic()
    approved_timed_out = ordinary_timed_out
    approved_hits = approved_hits[:candidate_limit]
    approved_ms = int((time.monotonic() - approved_started) * 1000)
    source_meta = (
        ((gateway_bundle.trace.get("provider") or {}).get("document_source") or {})
        if gateway_bundle
        else {}
    )
    source_timed_out = ordinary_timed_out
    source_ms = 0
    retrieval_deadline_exceeded = bool(
        _deadline_exceeded()
        or ordinary_timed_out
        or approved_timed_out
        or source_timed_out
    )

    buckets = {
        "approved_knowledge": [
            {
                **_normalize_hit(hit, tier="approved_knowledge"),
                "source_bucket": "approved_knowledge",
            }
            for hit in approved_hits[:candidate_limit]
        ],
        "ordinary_kb": [
            {
                **_normalize_hit(hit, tier="source_document"),
                "source_bucket": "ordinary_kb",
            }
            for hit in ordinary_hits[:candidate_limit]
        ],
        "document_source": [
            {
                **_normalize_hit(hit, tier="source_document"),
                "source_bucket": "document_source",
            }
            for hit in source_hits[:source_candidate_limit]
        ],
    }
    if scope.get("exclude_raw_structural_candidates"):
        for bucket_name in ("ordinary_kb", "document_source"):
            buckets[bucket_name] = [
                candidate
                for candidate in buckets[bucket_name]
                if not _is_raw_structural_candidate(candidate)
            ]
    if buckets["approved_knowledge"] and not _deadline_exceeded():
        _, hydration_timed_out = _run_retrieval_adapter_with_deadline(
            conn,
            deadline_monotonic=retrieval_deadline_monotonic,
            call=lambda: _hydrate_approved_source_refs(
                conn,
                buckets["approved_knowledge"],
            ),
            fallback=None,
        )
        retrieval_deadline_exceeded = bool(
            retrieval_deadline_exceeded or hydration_timed_out
        )
    fast_pool, full_pool, omitted_count = assemble_fast_candidate_pool(
        buckets,
        limit=top_k,
    )
    kb_modes = {
        str(candidate.get("retrieval_mode") or "")
        for candidate in full_pool
        if candidate.get("retrieval_mode")
    }
    has_semantic_hit = any(
        float((candidate.get("retrieval_scores") or {}).get("semantic") or 0.0) != 0.0
        for candidate in full_pool
    )
    retrieval_mode = (
        "hybrid"
        if source_meta.get("retrieval_mode") == "hybrid"
        or "hybrid" in kb_modes
        or has_semantic_hit
        else "lexical_only"
    )
    return fast_pool, full_pool, {
        "retrieval_mode": retrieval_mode,
        "reranker_applied": False,
        "source_embedding_status": source_meta.get("embedding_status"),
        "query_embedding_status": shared_embedding_status,
        "query_embedding_reused": semantic_enabled,
        "query_embedding_timeout_ms": int(query_embedding_timeout_seconds * 1000),
        "retrieval_deadline_ms": int(retrieval_deadline_seconds * 1000),
        "retrieval_deadline_exceeded": retrieval_deadline_exceeded,
        "semantic_degraded": semantic_degraded,
        "semantic_degradation_reason": semantic_degradation_reason,
        "retrieval_contract_version": (
            gateway_bundle.trace.get("retrieval_contract_version") if gateway_bundle else None
        ),
        "authorization_scope_hash": (
            gateway_bundle.trace.get("authorization_scope_hash") if gateway_bundle else None
        ),
        "retrieval_receipt": gateway_bundle.receipt if gateway_bundle else None,
        "parent_context_count": (
            len(gateway_bundle.parent_contexts) if gateway_bundle else 0
        ),
        "context_truncated": bool(
            gateway_bundle.trace.get("context_truncated") if gateway_bundle else False
        ),
        # Private orchestration input. ``run_dual_layer_rag_v2`` removes it
        # before returning public retrieval metadata and passes it to the LLM
        # only as context-only text; exact supports remain child candidates.
        "_parent_contexts": (
            [dict(item) for item in gateway_bundle.parent_contexts]
            if gateway_bundle
            else []
        ),
        "explicit_clause_references": (
            list(gateway_bundle.trace.get("explicit_clause_references") or [])
            if gateway_bundle
            else []
        ),
        "explicit_clause_anchor_count": (
            int(gateway_bundle.trace.get("explicit_clause_anchor_count") or 0)
            if gateway_bundle
            else 0
        ),
        "limitations": list(gateway_bundle.limitations) if gateway_bundle else [],
        "adapter_timings_ms": {
            "query_embedding": query_embedding_ms,
            "approved_knowledge": approved_ms,
            "ordinary_kb": ordinary_ms,
            "document_source": source_ms,
        },
        "candidate_counts": {
            "approved": len(buckets["approved_knowledge"]),
            "ordinary_source": len(buckets["ordinary_kb"]),
            "document_source": len(buckets["document_source"]),
        },
        "fast_candidate_ids": [
            str(candidate.get("candidate_id") or "")
            for candidate in fast_pool
        ],
        "raw_candidate_count": len(full_pool),
        "omitted_candidate_count": omitted_count,
    }


def _default_answerability_call(context: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return get_llm_client().call_structured(
        task_name=ANSWERABILITY_TASK,
        context=context,
        output_model=DocumentRagAnswerabilityResult,
        model_override=resolve_task_model(ANSWERABILITY_TASK),
        deterministic=True,
    )


def _default_answerability_v2_call(context: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return get_llm_client().call_structured(
        task_name=ANSWERABILITY_V2_TASK,
        context=context,
        output_model=DefaultAgentKbDecisionWireV2,
        model_override=resolve_task_model(ANSWERABILITY_V2_TASK),
        deterministic=True,
        response_json_schema=_v2_constrained_response_schema(
            list(context.get("candidates") or []),
            question=str(context.get("question") or ""),
            question_units=(
                list(context.get("question_units") or [])
                or None
            ),
        ),
    )


def assess_answerability_v2(
    *,
    question: str,
    candidates: list[dict[str, Any]],
    call_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] = _default_answerability_v2_call,
    require_model_name: str | None = None,
    context_extra: dict[str, Any] | None = None,
    span_query: str | None = None,
    question_units: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        unit_records = _v2_effective_question_unit_records(
            question,
            question_units,
        )
    except ValueError as exc:
        return (
            _v2_decision_error(
                "contract_invalid",
                meta={"llm_mode": "error"},
                duration_ms=0,
                error_kind=str(exc),
            ),
            {"llm_mode": "error"},
        )
    bounded: list[dict[str, Any]] = []
    for candidate in candidates[:ANSWERABILITY_V2_MODEL_CANDIDATE_LIMIT]:
        candidate_id = str(candidate.get("candidate_id") or "")
        question_unit_spans = []
        spans: list[str] = []
        for unit in unit_records:
            # The host validator accepts any of the top `V2_UNIT_SPAN_LIMIT`
            # spans for this unit; offering the model fewer than that hid the
            # answering sentence behind a topically similar neighbour.
            unit_spans = _extractive_quote_spans(
                unit["text"],
                candidate,
                limit=V2_UNIT_SPAN_LIMIT,
            )
            question_unit_spans.append({
                "question_unit_id": unit["question_unit_id"],
                "extractive_spans": unit_spans,
            })
            for span in unit_spans:
                if span not in spans:
                    spans.append(span)
        bounded.append({
            "candidate_id": candidate_id,
            "extractive_spans": spans,
            "question_unit_spans": question_unit_spans,
        })
    started = time.monotonic()
    meta: dict[str, Any] = {}
    try:
        call_context = {
            "source_kind": "document_rag",
            "source_id": "document-rag-answerability-v2",
            "question": str(question or "").strip(),
            "question_units": unit_records,
            "candidates": bounded,
        }
        if context_extra:
            call_context.update(context_extra)
        raw, meta = call_fn(call_context)
    except Exception as exc:  # noqa: BLE001 - v2 classifies model failure explicitly
        duration_ms = int((time.monotonic() - started) * 1000)
        meta = {"llm_mode": "error", "error_kind": type(exc).__name__}
        return (
            _v2_decision_error(
                "model_error",
                meta=meta,
                duration_ms=duration_ms,
                error_kind=type(exc).__name__,
            ),
            meta,
        )
    duration_ms = int((time.monotonic() - started) * 1000)

    if meta.get("validation_error") or any(
        str(item.get("name") or "") == "schema_fallback"
        for item in (meta.get("tool_calls") or [])
        if isinstance(item, dict)
    ):
        return (
            _v2_decision_error(
                "schema_invalid",
                meta=meta,
                duration_ms=duration_ms,
                error_kind="schema_validation_fallback",
            ),
            meta,
        )
    if str(meta.get("llm_mode") or "") not in {"remote", "mock"}:
        return (
            _v2_decision_error(
                "model_error",
                meta=meta,
                duration_ms=duration_ms,
                error_kind=str(meta.get("error_kind") or meta.get("llm_mode") or "model_error"),
            ),
            meta,
        )
    if require_model_name is not None and (
        str(meta.get("model_name") or "") != require_model_name
        or not str(meta.get("model_id") or "").strip()
    ):
        return (
            _v2_decision_error(
                "model_error",
                meta=meta,
                duration_ms=duration_ms,
                error_kind="registry_model_route_mismatch",
            ),
            meta,
        )

    try:
        parsed = DefaultAgentKbDecisionWireV2.model_validate(raw)
    except Exception as exc:  # noqa: BLE001 - schema errors must remain distinguishable from none
        return (
            _v2_decision_error(
                "schema_invalid",
                meta=meta,
                duration_ms=duration_ms,
                error_kind=type(exc).__name__,
            ),
            meta,
        )
    if parsed.decision_status != "ok":
        return (
            _v2_decision_error(
                "contract_invalid",
                meta=meta,
                duration_ms=duration_ms,
                error_kind="model_returned_non_ok_status",
            ),
            meta,
        )

    candidate_by_id = {
        str(candidate.get("candidate_id") or ""): candidate
        for candidate in candidates[:ANSWERABILITY_V2_MODEL_CANDIDATE_LIMIT]
        if str(candidate.get("candidate_id") or "")
    }
    unit_by_id = {
        item["question_unit_id"]: item["text"]
        for item in unit_records
    }
    disposition_unit_ids: set[str] = set()
    finalized_resolved_claims: list[dict[str, Any]] = []
    try:
        for claim in parsed.resolved_claims:
            unit_id = str(claim.question_unit_id or "").strip()
            unit_text = unit_by_id.get(unit_id)
            if unit_text is None:
                raise ValueError("unknown_question_unit_id")
            if unit_id in disposition_unit_ids:
                raise ValueError("duplicate_question_unit_disposition")
            disposition_unit_ids.add(unit_id)
            if len(claim.supports) != 1:
                raise ValueError("claim_requires_one_support")
            claim_groups: dict[str, dict[str, Any]] = {}
            for support in claim.supports:
                candidate = candidate_by_id.get(support.candidate_id)
                if candidate is None:
                    raise ValueError("unknown_candidate_id")
                normalized_quote = canonicalize_extractive_text(support.exact_quote)
                normalized_candidate = canonicalize_extractive_text(
                    str(candidate.get("text") or "")[:1600]
                )
                if not normalized_quote or normalized_quote not in normalized_candidate:
                    raise ValueError("exact_quote_not_in_candidate")
                unit_spans = {
                    canonicalize_extractive_text(span)
                    for span in _extractive_quote_spans(
                        unit_text,
                        candidate,
                        limit=V2_UNIT_SPAN_LIMIT,
                    )
                }
                if normalized_quote not in unit_spans:
                    raise ValueError("quote_not_extractive_for_question_unit")
                if not _v2_quote_supports_question_unit(
                    unit_text,
                    support.exact_quote,
                    source_context=str(candidate.get("doc_title") or ""),
                ):
                    raise ValueError("quote_not_relevant_to_question_unit")
                group = claim_groups.setdefault(
                    normalized_quote,
                    {
                        "question_unit_id": unit_id,
                        "text": support.exact_quote,
                        "supports": [],
                    },
                )
                group["supports"].append(support.model_dump())
            if not claim_groups:
                raise ValueError("empty_claim")
            # A model may group differently worded sources into one wire claim.
            # Split them deterministically so every final claim remains exactly
            # equal to every support quote, as required by the v2 contract.
            finalized_resolved_claims.extend(claim_groups.values())
        finalized_unresolved_claims: list[dict[str, Any]] = []
        for unresolved in parsed.unresolved_claims:
            unit_id = str(unresolved.question_unit_id or "").strip()
            unit_text = unit_by_id.get(unit_id)
            if unit_text is None:
                raise ValueError("unknown_question_unit_id")
            if unit_id in disposition_unit_ids:
                raise ValueError("duplicate_question_unit_disposition")
            if (
                canonicalize_extractive_text(unresolved.text)
                != canonicalize_extractive_text(unit_text)
            ):
                raise ValueError("question_unit_text_mismatch")
            disposition_unit_ids.add(unit_id)
            finalized_unresolved_claims.append({
                "question_unit_id": unit_id,
                "text": unit_text,
                "reason": unresolved.reason,
            })
        if disposition_unit_ids != set(unit_by_id):
            raise ValueError("question_unit_coverage_incomplete")
    except ValueError as exc:
        return (
            _v2_decision_error(
                "contract_invalid",
                meta=meta,
                duration_ms=duration_ms,
                error_kind=str(exc),
            ),
            meta,
        )

    # An explicit multi-item request cannot be satisfied by a quote that does
    # not state that count. Such a unit is demoted to unresolved rather than
    # rejected outright: `partial`/`none` is exactly what lets the existing
    # bounded deep path re-check the omitted candidates, where the fully
    # supported paragraph usually sits.
    unit_order = {item["question_unit_id"]: index for index, item in enumerate(unit_records)}
    satisfied_unit_ids: set[str] = set()
    for claim in finalized_resolved_claims:
        claim_unit_id = str(claim["question_unit_id"])
        cardinal = _v2_requested_cardinal(unit_by_id[claim_unit_id])
        if cardinal is None or _v2_quote_states_requested_cardinal(
            str(claim["text"]), cardinal
        ):
            satisfied_unit_ids.add(claim_unit_id)
    incomplete_unit_ids = [
        unit_id
        for unit_id in dict.fromkeys(
            str(claim["question_unit_id"]) for claim in finalized_resolved_claims
        )
        if unit_id not in satisfied_unit_ids
    ]
    answerability = parsed.answerability
    if incomplete_unit_ids:
        finalized_resolved_claims = [
            claim
            for claim in finalized_resolved_claims
            if str(claim["question_unit_id"]) in satisfied_unit_ids
        ]
        finalized_unresolved_claims.extend(
            {
                "question_unit_id": unit_id,
                "text": unit_by_id[unit_id],
                "reason": "not_found",
            }
            for unit_id in incomplete_unit_ids
        )
        finalized_unresolved_claims.sort(
            key=lambda item: unit_order.get(str(item["question_unit_id"]), 0)
        )
        answerability = "partial" if finalized_resolved_claims else "none"

    result = DefaultAgentKbDecisionV2(
        contract_version=parsed.contract_version,
        decision_status=parsed.decision_status,
        answerability=answerability,
        resolved_claims=finalized_resolved_claims,
        unresolved_claims=finalized_unresolved_claims,
        clarifying_question=parsed.clarifying_question,
        audit=DefaultAgentKbDecisionAuditV2(
            model_name=str(meta.get("model_name") or ""),
            model_id=str(meta.get("model_id") or "").strip() or None,
            prompt_hash=str(meta.get("prompt_hash") or ""),
            llm_mode=str(meta.get("llm_mode") or "error"),
            validation_status="valid",
            candidate_ids_valid=True,
            extractive_claims_valid=True,
            incomplete_cardinal_units=list(incomplete_unit_ids),
            fallback_used=False,
            duration_ms=duration_ms,
        ),
    ).model_dump()
    return result, meta


def assess_answerability(
    *,
    question: str,
    candidates: list[dict[str, Any]],
    call_fn: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] = _default_answerability_call,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not candidates:
        return DocumentRagAnswerabilityResult().model_dump(), {"llm_mode": "not_called"}
    bounded = [
        {
            "candidate_id": candidate["candidate_id"],
            "evidence_tier": candidate["evidence_tier"],
            "doc_title": candidate.get("doc_title"),
            "page_no": candidate.get("page_no"),
            "source_type": candidate.get("source_type"),
            "text": str(candidate.get("text") or "")[:1600],
        }
        for candidate in candidates[:12]
    ]
    try:
        raw, meta = call_fn(
            {
                "source_kind": "document_rag",
                "source_id": "document-rag-answerability",
                "question": str(question or "").strip(),
                "candidates": bounded,
            }
        )
        result = DocumentRagAnswerabilityResult.model_validate(raw).model_dump()
    except Exception as exc:  # noqa: BLE001 - retrieval must fail closed on model errors
        return DocumentRagAnswerabilityResult().model_dump(), {
            "llm_mode": "error",
            "error_kind": type(exc).__name__,
        }
    if str(meta.get("llm_mode") or "") not in {"remote", "mock"}:
        return DocumentRagAnswerabilityResult().model_dump(), meta

    candidate_ids = {candidate["candidate_id"] for candidate in candidates}
    selected = list(dict.fromkeys(str(value or "") for value in result["selected_candidate_ids"] if str(value or "")))
    if any(candidate_id not in candidate_ids for candidate_id in selected):
        return DocumentRagAnswerabilityResult().model_dump(), {**meta, "invalid_selected_candidate": True}
    if result["answerability"] in {"direct", "partial"} and not selected:
        return DocumentRagAnswerabilityResult().model_dump(), {**meta, "missing_selected_candidate": True}
    if result["answerability"] in {"none", "needs_clarification", "conflict"}:
        result["answer_text"] = ""
        result["selected_candidate_ids"] = []
    else:
        result["selected_candidate_ids"] = selected
    if result["answerability"] == "none" and _AGE_RANGE_QUERY_RE.search(str(question or "")):
        result["answerability"] = "needs_clarification"
        result["missing_information"] = result["missing_information"] or "缺少具体药物和目标人群"
        result["clarifying_question"] = "请明确具体抗癫痫药物，以及关注儿童、成人、孕妇还是老年人。"
    return result, meta


def _v2_registry_model_requirement() -> str | None:
    settings = get_settings()
    return (
        ANSWERABILITY_V2_MODEL
        if getattr(settings, "model_registry_enabled", "false") == "true"
        else None
    )


def _merge_v2_partial_decisions(
    fast_decision: dict[str, Any],
    deep_decision: dict[str, Any],
) -> dict[str, Any]:
    if deep_decision.get("decision_status") != "ok":
        return deep_decision
    merged = dict(deep_decision)
    frozen_resolved = list(fast_decision.get("resolved_claims") or [])
    deep_resolved = list(deep_decision.get("resolved_claims") or [])
    seen_unit_ids = {
        str(claim.get("question_unit_id") or "")
        for claim in frozen_resolved
        if isinstance(claim, dict)
    }
    deep_resolved = [
        claim
        for claim in deep_resolved
        if str((claim or {}).get("question_unit_id") or "") not in seen_unit_ids
    ]
    deep_answerability = deep_decision.get("answerability")
    if deep_answerability == "direct":
        merged["answerability"] = "direct"
        merged["resolved_claims"] = [
            *frozen_resolved,
            *deep_resolved,
        ]
        merged["unresolved_claims"] = []
    elif deep_answerability == "partial":
        merged["answerability"] = "partial"
        merged["resolved_claims"] = [
            *frozen_resolved,
            *deep_resolved,
        ]
    else:
        merged["answerability"] = "partial"
        merged["resolved_claims"] = frozen_resolved
        merged["unresolved_claims"] = (
            list(deep_decision.get("unresolved_claims") or [])
            or list(fast_decision.get("unresolved_claims") or [])
        )
        merged["clarifying_question"] = str(
            deep_decision.get("clarifying_question")
            or fast_decision.get("clarifying_question")
            or ""
        )
    return DefaultAgentKbDecisionV2.model_validate(merged).model_dump()


def _select_v2_deep_candidates(
    question: str,
    candidates: list[dict[str, Any]],
    *,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Select only omitted candidates with a claimable extractive span.

    The former BGE reranker scored every omitted candidate synchronously. For
    the Default Agent evidence contract that work is unnecessary: a candidate
    without an extractive span can never support a final claim.
    """

    selected: list[dict[str, Any]] = []
    for candidate in candidates:
        spans = _extractive_quote_spans(question, candidate, limit=1)
        if not spans:
            continue
        selected.append({
            **candidate,
            "extractive_spans": spans,
        })
        if len(selected) >= max(1, int(limit)):
            break
    return selected


def _v2_strong_extractive_candidates(
    question: str,
    candidates: list[dict[str, Any]],
    *,
    limit: int = 12,
) -> list[dict[str, Any]]:
    analysis_requirements = []
    for unit in _v2_question_units(question):
        analysis = analyze_source_grounding_text(_v2_span_scoring_text(unit))
        query_anchors = {
            term.primary for term in analysis.terms if term.clinical_anchor
        }
        # Standalone numbers and generic modifiers can match for the wrong
        # reason: e.g. "5%浓度" matched "(5)" and "血药浓度".
        distinctive_query_anchors = {
            term.primary
            for term in analysis.terms
            if term.clinical_anchor
            and float(term.weight) >= 3.0
            and not str(term.primary).isdigit()
        }
        analysis_requirements.append((
            analysis,
            min(3, max(2, len(query_anchors))),
            distinctive_query_anchors,
            min(2, len(distinctive_query_anchors)),
        ))
    selected: list[dict[str, Any]] = []
    for candidate in candidates:
        spans = _extractive_quote_spans(question, candidate, limit=3)
        strong_spans: list[str] = []
        for span in spans:
            is_strong = False
            for (
                analysis,
                required_anchor_count,
                distinctive_query_anchors,
                required_distinctive_count,
            ) in analysis_requirements:
                details = score_source_grounding_text(
                    analysis,
                    span,
                    coverage_floor=0.50,
                )
                matched_anchor_names = {
                    term.primary
                    for term in details.get("matched_anchors") or []
                }
                if (
                    bool(details.get("admitted"))
                    and len(matched_anchor_names) >= required_anchor_count
                    and len(matched_anchor_names & distinctive_query_anchors)
                    >= required_distinctive_count
                ):
                    is_strong = True
                    break
            if is_strong:
                strong_spans.append(span)
        if not strong_spans:
            continue
        selected.append({
            **candidate,
            "extractive_spans": strong_spans,
        })
        if len(selected) >= max(1, int(limit)):
            break
    return selected


def _merge_v2_candidate_lists(
    *candidate_lists: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for candidates in candidate_lists:
        for candidate in candidates:
            key = _v2_candidate_dedupe_key(candidate)
            if key in seen:
                continue
            seen.add(key)
            merged.append(candidate)
    return merged


def _v2_host_clarification_result(
    primary_query: str,
    *,
    reason: str,
) -> dict[str, Any]:
    """Pre-retrieval clarification: zero candidates, zero retrieval, zero calls."""

    decision = DefaultAgentKbDecisionV2(
        contract_version="default_agent_kb_decision_v2",
        decision_status="ok",
        answerability="needs_clarification",
        resolved_claims=[],
        unresolved_claims=[],
        clarifying_question=V2_AMBIGUOUS_COMPOUND_CLARIFICATION,
        audit=DefaultAgentKbDecisionAuditV2(
            model_name="",
            model_id=None,
            prompt_hash="",
            llm_mode="not_called",
            validation_status="valid",
            candidate_ids_valid=False,
            extractive_claims_valid=False,
            fallback_used=False,
            duration_ms=0,
        ),
    ).model_dump()
    retrieval_meta = {
        "retrieval_mode": "lexical_only",
        "reranker_applied": False,
        "question_unitization_status": "needs_clarification",
        "question_unitization_reason": reason,
        "answerability_call_count": 0,
        "retrieval_deadline_exceeded": False,
        "semantic_degraded": False,
        "semantic_degradation_reason": "",
        "candidate_counts": {
            "approved": 0,
            "ordinary_source": 0,
            "document_source": 0,
        },
        "fast_candidate_ids": [],
        "raw_candidate_count": 0,
        "omitted_candidate_count": 0,
    }
    return {
        **decision,
        "evidence_query": primary_query,
        "retrieval_path": "host_clarification",
        "retrieval_mode": "lexical_only",
        "reranker_applied": False,
        "retrieval_meta": retrieval_meta,
        "candidate_records": [],
        "conflict_candidates": [],
        "conflict_scope": "fast_checked_candidates",
        "checked_candidate_ids": [],
        "fast_checked_candidate_ids": [],
        "deep_checked_candidate_ids": [],
        "checked_candidate_count": 0,
        "omitted_candidate_count": 0,
        "corpus_conflict_exhaustive": False,
        "timings_ms": {
            "hybrid_retrieval_total": 0,
            "fast_answerability": 0,
            "rerank": 0,
            "deep_answerability": 0,
            "host_validation_and_render": 0,
            "tool_total": 0,
        },
    }


def run_dual_layer_rag_v2(
    conn: Any,
    *,
    question: str,
    retrieval_query: str | None,
    scope: dict[str, Any],
    collection_id: str = "",
    top_k: int = 12,
    rerank_fn: Callable[..., list[dict[str, Any]]] = rerank,
    answerability_call: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] = _default_answerability_v2_call,
    general_run_id: str | None = None,
    authorization_context: AuthorizationContext | None = None,
) -> dict[str, Any]:
    primary_query = str(question or "").strip() or str(retrieval_query or "").strip()
    supplemental_query = str(retrieval_query or "").strip()
    unitization = _v2_question_unitization(question)
    if unitization["status"] == "needs_clarification":
        # A compound request that cannot be split reliably must be clarified
        # before retrieval; answering one of its parts as `direct` would be an
        # incomplete answer that looks complete.
        return _v2_host_clarification_result(
            primary_query,
            reason=str(unitization["reason"]),
        )
    question_unit_records = [dict(item) for item in unitization["units"]]
    retrieval_started = time.monotonic()
    fast_candidates, all_candidates, retrieval_meta = retrieve_dual_layer_candidates_v2(
        conn,
        query=primary_query,
        scope=scope,
        collection_id=collection_id,
        top_k=max(12, int(top_k)),
        authorization_context=authorization_context,
    )
    parent_contexts = list(retrieval_meta.pop("_parent_contexts", []) or [])
    primary_strong_candidates = _v2_strong_extractive_candidates(
        primary_query,
        fast_candidates,
        limit=12,
    )
    supplemental_meta: dict[str, Any] = {}
    supplemental_used = False
    total_retrieval_budget_seconds = min(
        float(
            getattr(
                get_settings(),
                "default_agent_kb_retrieval_deadline_seconds",
                ANSWERABILITY_V2_RETRIEVAL_DEADLINE_SECONDS,
            )
        ),
        ANSWERABILITY_V2_RETRIEVAL_DEADLINE_SECONDS,
    )
    remaining_retrieval_budget_seconds = max(
        0.0,
        total_retrieval_budget_seconds
        - (time.monotonic() - retrieval_started),
    )
    if (
        supplemental_query
        and canonicalize_extractive_text(supplemental_query)
        != canonicalize_extractive_text(primary_query)
        and not primary_strong_candidates
        and not bool(retrieval_meta.get("semantic_degraded"))
        and not bool(retrieval_meta.get("retrieval_deadline_exceeded"))
        and remaining_retrieval_budget_seconds >= 0.1
    ):
        supplemental_fast, supplemental_all, supplemental_meta = (
            retrieve_dual_layer_candidates_v2(
                conn,
                query=supplemental_query,
                scope=scope,
                collection_id=collection_id,
                top_k=max(12, int(top_k)),
                embedding_timeout_budget_seconds=remaining_retrieval_budget_seconds,
                retrieval_deadline_budget_seconds=remaining_retrieval_budget_seconds,
                semantic_enabled=False,
                context_token_budget=0,
                authorization_context=authorization_context,
            )
        )
        supplemental_strong_candidates = _v2_strong_extractive_candidates(
            primary_query,
            supplemental_fast,
            limit=12,
        )
        if supplemental_strong_candidates:
            fast_candidates = _merge_v2_candidate_lists(
                supplemental_strong_candidates,
                fast_candidates,
            )[:12]
            all_candidates = _merge_v2_candidate_lists(
                supplemental_strong_candidates,
                all_candidates,
                supplemental_all,
            )
            supplemental_used = True
    supplemental_semantic_degraded = bool(
        supplemental_meta.get("semantic_degraded")
    )
    supplemental_degradation_reason = str(
        supplemental_meta.get("semantic_degradation_reason") or ""
    )
    combined_degradation_reason = str(
        retrieval_meta.get("semantic_degradation_reason") or ""
    )
    if supplemental_degradation_reason:
        combined_degradation_reason = (
            f"{combined_degradation_reason};{supplemental_degradation_reason}"
            if combined_degradation_reason
            and supplemental_degradation_reason not in combined_degradation_reason
            else supplemental_degradation_reason
        )
    retrieval_meta = {
        **retrieval_meta,
        "semantic_degraded": bool(
            retrieval_meta.get("semantic_degraded")
            or supplemental_semantic_degraded
        ),
        "semantic_degradation_reason": combined_degradation_reason,
        "query_source": "user_question_primary",
        "agent_retrieval_query_present": bool(supplemental_query),
        "agent_retrieval_query_used": supplemental_used,
        "agent_retrieval_query_usage": (
            "supplemental_lexical_only" if supplemental_used else "not_used"
        ),
        "supplemental_retrieval_mode": supplemental_meta.get("retrieval_mode"),
        "supplemental_query_embedding_status": supplemental_meta.get(
            "query_embedding_status"
        ),
        "supplemental_adapter_timings_ms": supplemental_meta.get(
            "adapter_timings_ms"
        ) or {},
        "supplemental_retrieval_deadline_exceeded": bool(
            supplemental_meta.get("retrieval_deadline_exceeded")
        ),
        "fast_candidate_ids": [
            str(candidate.get("candidate_id") or "")
            for candidate in fast_candidates
        ],
    }
    hybrid_retrieval_ms = int((time.monotonic() - retrieval_started) * 1000)
    retrieval_meta["retrieval_deadline_exceeded"] = bool(
        retrieval_meta.get("retrieval_deadline_exceeded")
        or retrieval_meta.get("supplemental_retrieval_deadline_exceeded")
        or hybrid_retrieval_ms >= int(total_retrieval_budget_seconds * 1000)
    )
    required_model = _v2_registry_model_requirement()
    answerability_call_count = 1

    fast_decision, _fast_meta = assess_answerability_v2(
        question=question,
        candidates=fast_candidates,
        call_fn=answerability_call,
        require_model_name=required_model,
        span_query=primary_query,
        question_units=question_unit_records,
        context_extra={
            "retrieval_path": "fast",
            "parent_contexts": parent_contexts,
            **({"general_run_id": general_run_id} if general_run_id else {}),
        },
    )
    final_decision = fast_decision
    retrieval_path = "fast"
    checked_candidates = fast_candidates
    rerank_ms = 0
    deep_answerability_ms = 0
    reranker_applied = False
    omitted_count = max(0, len(all_candidates) - len(fast_candidates))

    fast_status = str(fast_decision.get("decision_status") or "")
    fast_answerability = fast_decision.get("answerability")
    deep_question = question
    deep_question_units = question_unit_records
    deep_context_extra: dict[str, Any] = {
        "retrieval_path": "deep",
        "parent_contexts": parent_contexts,
        **({"general_run_id": general_run_id} if general_run_id else {}),
    }
    if fast_answerability == "partial":
        unresolved = list(fast_decision.get("unresolved_claims") or [])
        deep_question_units = [
            {
                "question_unit_id": str(item.get("question_unit_id") or ""),
                "text": str(item.get("text") or "").strip(),
            }
            for item in unresolved
            if str(item.get("question_unit_id") or "").strip()
            and str(item.get("text") or "").strip()
        ]
        deep_question = "\n".join(
            str(item.get("text") or "").strip()
            for item in unresolved
            if str(item.get("text") or "").strip()
        ) or question
        deep_context_extra.update({
            "deep_scope": "unresolved_claims_only",
            "frozen_resolved_claims": list(fast_decision.get("resolved_claims") or []),
        })
    fast_candidate_keys = {
        _v2_candidate_dedupe_key(candidate)
        for candidate in fast_candidates
    }
    omitted_candidates = [
        candidate
        for candidate in all_candidates
        if _v2_candidate_dedupe_key(candidate) not in fast_candidate_keys
    ]
    deep_candidates = _select_v2_deep_candidates(
        deep_question,
        omitted_candidates,
        limit=12,
    )
    retrieval_meta = {
        **retrieval_meta,
        "deep_selector": "extractive_spans",
        "deep_candidate_count": len(deep_candidates),
        "bge_reranker_skipped": True,
    }
    # A degraded query embedding is not a reason to skip the deep check. The
    # deep candidates above were already selected locally, by extractive-span
    # eligibility over candidates that are already in hand — no embedding, no
    # second retrieval, no new candidate. Vetoing on `semantic_degraded` threw
    # away an exact supported paragraph that the fast slice did not contain,
    # purely because the embedding endpoint had returned a transient error.
    # The deadline veto stays: that one bounds real remaining work.
    should_deep = (
        fast_status == "ok"
        and not bool(retrieval_meta.get("retrieval_deadline_exceeded"))
        and fast_answerability in {"partial", "none"}
        and bool(deep_candidates)
    )
    if should_deep:
        checked_candidates = deep_candidates
        retrieval_path = "deep"
        answerability_call_count += 1
        deep_decision, _deep_meta = assess_answerability_v2(
            question=deep_question,
            candidates=checked_candidates,
            call_fn=answerability_call,
            require_model_name=required_model,
            span_query=deep_question,
            question_units=deep_question_units,
            context_extra=deep_context_extra,
        )
        deep_answerability_ms = int(
            (deep_decision.get("audit") or {}).get("duration_ms") or 0
        )
        final_decision = (
            _merge_v2_partial_decisions(fast_decision, deep_decision)
            if fast_answerability == "partial"
            else deep_decision
        )

    checked_candidate_ids = [
        str(candidate.get("candidate_id") or "")
        for candidate in checked_candidates
        if str(candidate.get("candidate_id") or "")
    ]
    fast_candidate_ids = [
        str(candidate.get("candidate_id") or "")
        for candidate in fast_candidates
        if str(candidate.get("candidate_id") or "")
    ]
    candidate_by_id = {
        str(candidate.get("candidate_id") or ""): candidate
        for candidate in all_candidates
        if str(candidate.get("candidate_id") or "")
    }
    timings_ms = {
        "hybrid_retrieval_total": hybrid_retrieval_ms,
        "fast_answerability": int(
            (fast_decision.get("audit") or {}).get("duration_ms") or 0
        ),
        "rerank": rerank_ms,
        "deep_answerability": deep_answerability_ms,
        "host_validation_and_render": 0,
        "tool_total": 0,
    }
    return {
        **final_decision,
        "evidence_query": primary_query,
        "retrieval_path": retrieval_path,
        "retrieval_mode": retrieval_meta.get("retrieval_mode"),
        "reranker_applied": reranker_applied,
        "retrieval_meta": {
            **retrieval_meta,
            "reranker_applied": reranker_applied,
            "question_unitization_status": "ready",
            "question_unitization_reason": "",
            "answerability_call_count": answerability_call_count,
        },
        "candidate_records": list(candidate_by_id.values()),
        "conflict_candidates": (
            checked_candidates
            if final_decision.get("answerability") == "conflict"
            else []
        ),
        "conflict_scope": (
            "deep_checked_candidates"
            if retrieval_path == "deep"
            else "fast_checked_candidates"
        ),
        "checked_candidate_ids": checked_candidate_ids,
        "fast_checked_candidate_ids": fast_candidate_ids,
        "deep_checked_candidate_ids": (
            checked_candidate_ids if retrieval_path == "deep" else []
        ),
        "checked_candidate_count": len(checked_candidate_ids),
        "omitted_candidate_count": max(
            0,
            len(all_candidates) - len(checked_candidates),
        ),
        "corpus_conflict_exhaustive": False,
        "timings_ms": timings_ms,
    }


def run_dual_layer_rag(
    conn: Any,
    *,
    question: str,
    retrieval_query: str | None = None,
    scope: dict[str, Any],
    collection_id: str = "",
    top_k: int = 12,
    rerank_fn: Callable[..., list[dict[str, Any]]] = rerank,
    answerability_call: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] = _default_answerability_call,
    v2_answerability_call: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]] = _default_answerability_v2_call,
    use_v2: bool | None = None,
    general_run_id: str | None = None,
    authorization_context: AuthorizationContext | None = None,
) -> dict[str, Any]:
    if use_v2 is None:
        use_v2 = bool(
            getattr(get_settings(), "feature_default_agent_kb_grounding_v2", False)
        )
    if use_v2:
        return run_dual_layer_rag_v2(
            conn,
            question=question,
            retrieval_query=retrieval_query,
            scope=scope,
            collection_id=collection_id,
            top_k=top_k,
            rerank_fn=rerank_fn,
            answerability_call=v2_answerability_call,
            general_run_id=general_run_id,
            authorization_context=authorization_context,
        )
    candidates, retrieval_meta = retrieve_dual_layer_candidates(
        conn,
        query=str(retrieval_query or question),
        scope=scope,
        collection_id=collection_id,
        top_k=top_k,
        rerank_fn=rerank_fn,
        authorization_context=authorization_context,
    )
    decision, model_meta = assess_answerability(
        question=question,
        candidates=candidates,
        call_fn=answerability_call,
    )
    by_id = {candidate["candidate_id"]: candidate for candidate in candidates}
    selected = [by_id[value] for value in decision["selected_candidate_ids"] if value in by_id]
    tiers = {candidate["evidence_tier"] for candidate in selected}
    evidence_tier = (
        "mixed"
        if len(tiers) > 1
        else next(iter(tiers))
        if tiers
        else "none"
    )
    answerability = decision["answerability"]
    if answerability == "direct":
        answer_status = "possible_distillation_gap" if tiers == {"source_document"} else "answered"
    elif answerability == "partial":
        answer_status = "partial"
    elif answerability == "needs_clarification":
        answer_status = "needs_clarification"
    elif answerability == "conflict":
        answer_status = "evidence_conflict"
    else:
        answer_status = "not_found_in_document"
    return {
        "answer_status": answer_status,
        "answerability": answerability,
        "answer_text": decision["answer_text"],
        "clarifying_question": decision["clarifying_question"],
        "missing_information": decision["missing_information"],
        "evidence_tier": evidence_tier,
        "selected_candidates": selected,
        "retrieval_mode": retrieval_meta["retrieval_mode"],
        "reranker_applied": retrieval_meta["reranker_applied"],
        "retrieval_meta": retrieval_meta,
        "answerability_model_mode": model_meta.get("llm_mode"),
    }
