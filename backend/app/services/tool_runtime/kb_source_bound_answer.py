"""Bounded source adoption for experimental Default Agent KB answers.

This module deliberately does not perform semantic entailment.  It parses one
small linear block grammar, validates host-owned source identities, permits only
exact-text quote rebinding, and removes AI summaries that match the frozen
high-risk grammar.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
import unicodedata
from typing import Any, Iterable

from app.services.knowledge_source_projection_service import SourceReceipt
from app.services.tool_runtime.kb_citation_audit import _canonical_title


ORIGINAL_LABEL = "【原文】"
SUMMARY_LABEL = "【AI归纳】"
SOURCE_BOUND_FORMAT_FAILED_TEXT = (
    "本轮生成回答未满足当前来源格式要求，请重试或查看知识库资料。"
)
SOURCE_BOUND_NO_VERIFIABLE_SOURCE_TEXT = (
    "本轮知识库检索未形成可核验来源，当前不能提供知识库医学回答。"
    "请稍后重试或查看知识库资料。"
)
SOURCE_BOUND_ALL_BLOCKS_REMOVED_TEXT = (
    "本轮未形成满足当前来源和原文约束的回答，请缩小问题范围后重试。"
)
SOURCE_BOUND_INFERENCE_NOTICE = (
    "该回答由AI根据本轮知识库资料生成。普通解释、对象关系、缩写、"
    "指代和归纳结论可能由模型推断，请结合所列原文核对。"
)
SOURCE_BOUND_HIDDEN_NOTICE = (
    "部分命中本实验高风险规则的内容未满足直接原文要求，已由系统隐藏。"
)

_MAX_CANDIDATE_BYTES = 128 * 1024
_MAX_BLOCKS = 12
_MAX_TOTAL_SOURCE_REFS = 12
_MAX_ORIGINAL_BODY_CHARS = 600
_MAX_SUMMARY_BODY_CHARS = 500
_SOURCE_MARKER_RE = re.compile(
    r"^\[\[source:(src[1-9][0-9]*-[A-Za-z0-9]{1,32})\]\]$"
)
_SOURCE_MARKER_FRAGMENT_RE = re.compile(r"\[\[\s*source\s*:", re.IGNORECASE)
_MARKDOWN_FOOTNOTE_RE = re.compile(r"\[\^[^\]\r\n]+\]")
_SOURCE_LIST_RE = re.compile(
    r"^(?:[-*]\s*)?(?:来源|依据)\s*[:：]|^(?:[-*]\s*)?《[^》]+》\s*(?:第\s*\d+\s*页)?\s*$"
)

_FREQUENCY_RE = re.compile(
    r"(?:每日|每天|一日)\s*[零〇一二两三四五六七八九十百\d]+\s*次"
    r"|(?:每周|每月)\s*[零〇一二两三四五六七八九十百\d]+\s*次"
    r"|每(?:隔)?\s*[零〇一二两三四五六七八九十百\d]+\s*周\s*"
    r"[零〇一二两三四五六七八九十百\d]+\s*次"
    r"|隔周一次|每两周一次|一周一次|一月一次"
    r"|(?<![A-Za-z0-9])(?:q12h|q8h|q24h|bid|tid|qid)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_TIMING_TERMS = (
    "早餐前", "早餐后", "午餐前", "午餐后", "晚餐前", "晚餐后",
    "餐前", "餐后", "睡前", "空腹", "小时", "分钟", "疗程",
)
_ROUTE_TERMS = (
    "口服", "静脉滴注", "静滴", "静脉注射", "肌内注射", "肌肉注射",
    "皮下注射", "舌下含服", "吸入", "外用", "鼻饲", "经胃管", "直肠给药",
)
_FORMULATION_TERMS = (
    "干混悬剂", "混悬剂", "颗粒剂", "胶囊", "胶囊剂", "片剂", "注射液",
    "口服液", "溶液剂", "散剂", "滴丸", "肠溶片", "缓释片", "控释片",
)
_OPERATION_TERMS = (
    "配制", "调配", "组合", "联合规格", "拆分", "换算", "稀释", "混合",
    "研碎", "量取", "补服", "加倍", "双倍", "倍增", "凑成", "构成",
    "拼配", "达到目标剂量", "实现目标剂量",
)
_TARGET_QUANTITY_OPERATION_RE = re.compile(
    r"(?:可|能够)?\s*(?:达到|实现)\s*(?:[<>≤≥＞＜]=?\s*)?\d",
    re.IGNORECASE,
)
_NUMERIC_COMBINATION_RE = re.compile(
    r"\d(?:\.\d+)?(?:\s*(?:mg|kg|g|mcg|ug|μg|mL|ml))?\s*"
    r"(?:×|x|X|\*|\+|＋)\s*\d",
    re.IGNORECASE,
)
_MODAL_TERMS = (
    "不建议", "建议", "不应", "应", "不能", "不可", "可以", "能够", "无法",
    "必须", "禁止", "可",
)
_DRUG_ACTION_TERMS = (
    "服用", "给药", "用药", "剂量", "用量", "规格", "制剂", "疗程", "配制",
    "调配", "补服", "加倍", "换算", "混合", "稀释",
)
_LATIN_IDENTIFIER_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*")
_QUANTITY_RE = re.compile(
    r"(?:[<>≤≥＞＜]=?\s*)?\d+(?:\.\d+)?"
    r"(?:\s*(?:~|～|—|–|至)\s*\d+(?:\.\d+)?)?"
    r"(?:\s*(?:mg|kg|g|mcg|ug|μg|mL|ml|L|%|％|次|天|周|月|小时|分钟|d|h))?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SourceBoundCatalogEntry:
    source_ref: str
    receipt: SourceReceipt
    rank: int


@dataclass(frozen=True)
class SourceBoundBlock:
    kind: str
    body: str
    source_refs: tuple[str, ...]


@dataclass(frozen=True)
class SourceBoundAnswerResult:
    final_text: str
    adopted_receipts: tuple[SourceReceipt, ...] = ()
    removed_reasons: tuple[str, ...] = ()
    exact_text_source_rebound_count: int = 0
    error_reason: str | None = None
    format_invalid: bool = False


def _has_forbidden_control(value: str) -> bool:
    return any(
        unicodedata.category(character) == "Cc" and character not in "\n\r\t"
        for character in value
    )


def _looks_like_json_or_yaml(body: str) -> bool:
    stripped = body.lstrip()
    if stripped.startswith(("---", "```yaml", "```yml", "```json")):
        return True
    if not stripped.startswith(("{", "[")):
        return False
    try:
        json.loads(stripped)
    except (TypeError, ValueError, json.JSONDecodeError):
        return False
    return True


def parse_source_bound_blocks(candidate_text: str) -> tuple[SourceBoundBlock, ...] | None:
    """Parse the fixed block grammar in one pass; return ``None`` on any defect."""

    if not isinstance(candidate_text, str):
        return None
    if len(candidate_text.encode("utf-8")) > _MAX_CANDIDATE_BYTES:
        return None
    if "\x00" in candidate_text or _has_forbidden_control(candidate_text):
        return None

    lines = candidate_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    groups: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if not line.strip():
            if current:
                groups.append(current)
                current = []
            continue
        current.append(line)
    if current:
        groups.append(current)
    if not groups or len(groups) > _MAX_BLOCKS:
        return None

    blocks: list[SourceBoundBlock] = []
    total_refs = 0
    for group in groups:
        label = group[0]
        if label not in {ORIGINAL_LABEL, SUMMARY_LABEL}:
            return None
        marker_start = len(group)
        refs: list[str] = []
        while marker_start > 1:
            match = _SOURCE_MARKER_RE.fullmatch(group[marker_start - 1])
            if match is None:
                break
            refs.append(match.group(1))
            marker_start -= 1
        refs.reverse()
        if not 1 <= len(refs) <= 3:
            return None
        body_lines = group[1:marker_start]
        if not body_lines:
            return None
        if any(
            line in {ORIGINAL_LABEL, SUMMARY_LABEL}
            or _SOURCE_MARKER_FRAGMENT_RE.search(line)
            or _MARKDOWN_FOOTNOTE_RE.search(line)
            or _SOURCE_LIST_RE.search(line.strip())
            for line in body_lines
        ):
            return None
        body = "\n".join(body_lines)
        if not body.strip() or _looks_like_json_or_yaml(body):
            return None
        limit = (
            _MAX_ORIGINAL_BODY_CHARS
            if label == ORIGINAL_LABEL
            else _MAX_SUMMARY_BODY_CHARS
        )
        if len(body) > limit:
            return None
        total_refs += len(refs)
        if total_refs > _MAX_TOTAL_SOURCE_REFS:
            return None
        blocks.append(SourceBoundBlock(kind=label, body=body, source_refs=tuple(refs)))
    return tuple(blocks)


def _identity(entry: SourceBoundCatalogEntry) -> tuple[Any, ...]:
    receipt = entry.receipt
    return (
        receipt.document_id,
        receipt.page_no,
        receipt.exact_evidence_scope,
        receipt.origin_run_id,
    )


def _collision_keys(catalog: Iterable[SourceBoundCatalogEntry]) -> set[tuple[str, int | None]]:
    grouped: dict[tuple[str, int | None], set[str]] = {}
    for entry in catalog:
        receipt = entry.receipt
        key = (_canonical_title(receipt.document_name), receipt.page_no)
        if key[0]:
            grouped.setdefault(key, set()).add(receipt.document_id)
    return {key for key, document_ids in grouped.items() if len(document_ids) > 1}


def _span_in_latin_identifier(body: str, start: int, end: int) -> bool:
    return any(
        match.start() <= start and end <= match.end()
        for match in _LATIN_IDENTIFIER_RE.finditer(body)
    )


def _is_reference_number(body: str, start: int, end: int) -> bool:
    left = body.rfind("[", max(0, start - 12), start + 1)
    right = body.find("]", end, min(len(body), end + 12))
    return left >= 0 and right >= 0 and body[left + 1:right].replace("-", "").isdigit()


def _is_year_or_locator(body: str, literal: str, start: int, end: int) -> bool:
    digits = re.sub(r"\D", "", literal)
    suffix = body[end:end + 2]
    prefix = body[max(0, start - 3):start]
    if len(digits) == 4 and suffix.startswith("年"):
        return True
    return bool(re.search(r"第\s*$", prefix) and re.match(r"\s*(?:页|节)", suffix))


def _literal_occurs_exactly(question: str, literal: str) -> bool:
    if not literal:
        return False
    for match in re.finditer(re.escape(literal), question):
        before = question[match.start() - 1] if match.start() else ""
        after = question[match.end()] if match.end() < len(question) else ""
        if not (before.isdigit() and literal[0].isdigit()) and not (
            after.isdigit() and literal[-1].isdigit()
        ):
            return True
    return False


def high_risk_summary_reason(body: str, *, user_question: str) -> str | None:
    """Return the first frozen high-risk category hit, without semantic inference."""

    if _FREQUENCY_RE.search(body):
        return "frequency"
    if any(term in body for term in _TIMING_TERMS):
        return "administration_time"
    if any(term in body for term in _ROUTE_TERMS):
        return "route"
    if any(term in body for term in _FORMULATION_TERMS):
        return "formulation"
    if (
        any(term in body for term in _OPERATION_TERMS)
        or _TARGET_QUANTITY_OPERATION_RE.search(body)
        or _NUMERIC_COMBINATION_RE.search(body)
    ):
        return "preparation_operation"
    if any(modal in body for modal in _MODAL_TERMS) and any(
        action in body for action in _DRUG_ACTION_TERMS
    ):
        return "modal_drug_operation"

    for match in _QUANTITY_RE.finditer(body):
        literal = match.group(0)
        if _span_in_latin_identifier(body, match.start(), match.end()):
            continue
        if _is_reference_number(body, match.start(), match.end()):
            continue
        if _is_year_or_locator(body, literal, match.start(), match.end()):
            continue
        if _literal_occurs_exactly(user_question, literal):
            continue
        return "model_added_quantity"
    return None


def _unique_receipts(receipts: Iterable[SourceReceipt]) -> tuple[SourceReceipt, ...]:
    result: list[SourceReceipt] = []
    seen: set[str] = set()
    for receipt in receipts:
        if receipt.source_ref not in seen:
            seen.add(receipt.source_ref)
            result.append(receipt)
    return tuple(result)


def finalize_source_bound_answer(
    candidate_text: str,
    *,
    catalog: Iterable[SourceBoundCatalogEntry],
    user_question: str = "",
) -> SourceBoundAnswerResult:
    entries = tuple(sorted(catalog, key=lambda item: item.rank))
    blocks = parse_source_bound_blocks(candidate_text)
    if blocks is None:
        return SourceBoundAnswerResult(
            final_text=SOURCE_BOUND_FORMAT_FAILED_TEXT,
            format_invalid=True,
        )

    by_ref: dict[str, SourceBoundCatalogEntry] = {}
    for entry in entries:
        by_ref.setdefault(entry.source_ref, entry)
    claimed_refs = {source_ref for block in blocks for source_ref in block.source_refs}
    if any(source_ref not in by_ref for source_ref in claimed_refs):
        return SourceBoundAnswerResult(
            final_text="",
            error_reason="source_authenticity_invalid",
        )

    survivors: list[tuple[SourceBoundBlock, tuple[SourceReceipt, ...]]] = []
    removed: list[str] = []
    rebound_count = 0
    for block in blocks:
        if block.kind == ORIGINAL_LABEL:
            if len(block.source_refs) != 1:
                removed.append("original_source_count_invalid")
                continue
            declared = by_ref[block.source_refs[0]]
            excerpt = declared.receipt.excerpt or ""
            adopted = declared
            if block.body not in excerpt:
                matching = [
                    entry for entry in entries
                    if block.body in (entry.receipt.excerpt or "")
                ]
                groups: dict[tuple[Any, ...], list[SourceBoundCatalogEntry]] = {}
                for entry in matching:
                    groups.setdefault(_identity(entry), []).append(entry)
                if not groups:
                    removed.append("original_text_not_served")
                    continue
                if len(groups) > 1:
                    removed.append("original_text_source_ambiguous")
                    continue
                adopted = min(next(iter(groups.values())), key=lambda item: item.rank)
                rebound_count += 1
            survivors.append((block, (adopted.receipt,)))
            continue

        reason = high_risk_summary_reason(block.body, user_question=user_question)
        if reason is not None:
            removed.append(reason)
            continue
        survivors.append(
            (block, tuple(by_ref[source_ref].receipt for source_ref in block.source_refs))
        )

    if not survivors:
        return SourceBoundAnswerResult(
            final_text=SOURCE_BOUND_ALL_BLOCKS_REMOVED_TEXT,
            removed_reasons=tuple(removed),
            exact_text_source_rebound_count=rebound_count,
        )

    adopted_receipts = _unique_receipts(
        receipt for _block, receipts in survivors for receipt in receipts
    )
    collision_keys = _collision_keys(entries)
    if any(
        (_canonical_title(receipt.document_name), receipt.page_no) in collision_keys
        for receipt in adopted_receipts
    ):
        return SourceBoundAnswerResult(
            final_text="",
            removed_reasons=tuple(removed),
            exact_text_source_rebound_count=rebound_count,
            error_reason="ambiguous_document_name",
        )

    final_parts = [block.body.strip() for block, _receipts in survivors]
    if any(block.kind == SUMMARY_LABEL for block, _receipts in survivors):
        final_parts.append(SOURCE_BOUND_INFERENCE_NOTICE)
    if removed:
        final_parts.append(SOURCE_BOUND_HIDDEN_NOTICE)
    final_text = "\n\n".join(part for part in final_parts if part).strip()
    if not final_text or len(final_text.encode("utf-8")) > _MAX_CANDIDATE_BYTES:
        return SourceBoundAnswerResult(
            final_text=SOURCE_BOUND_ALL_BLOCKS_REMOVED_TEXT,
            removed_reasons=tuple(removed) + ("final_text_invalid",),
            exact_text_source_rebound_count=rebound_count,
        )
    return SourceBoundAnswerResult(
        final_text=final_text,
        adopted_receipts=adopted_receipts,
        removed_reasons=tuple(removed),
        exact_text_source_rebound_count=rebound_count,
    )
