"""Development-only block filter for unsupported high-risk KB answer atoms.

The filter deliberately does not attempt medical semantic entailment. It keeps
ordinary prose and removes only a whole deterministic block when a concrete
high-risk atom added by the model is absent from both the user question and
every accepted host-owned source excerpt.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import unicodedata
from typing import Any, Iterable, Mapping, Sequence


FILTER_MODE_OFF = "off"
FILTER_MODE_BALANCED = "balanced"

PARTIAL_FILTER_NOTICE = (
    "部分具体剂量、频次、疗程、剂型或配制操作因缺少直接原文支持，已由系统隐藏。"
)
ALL_FILTERED_NOTICE = (
    "本轮已找到相关知识库内容，但生成回答中的具体医疗内容未获得直接原文支持。"
    "请查看引用原文。"
)
AI_INFERENCE_NOTICE = (
    "该回答由AI根据本轮知识库结果生成。对象关系、缩写、指代和解释性结论可能由模型推断，"
    "请结合引用原文核对。"
)
KB_UNVERIFIED_FALLBACK_NOTICE = (
    "本轮知识库检索未形成可核验来源。以下仅保留不含新增具体剂量、频次、疗程、剂型或配制操作的"
    "一般性AI说明，请勿据此进行用药或临床决策。"
)


@dataclass(frozen=True)
class HighRiskAtom:
    text: str
    category: str
    start: int
    end: int
    support: str

    def to_private_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "category": self.category,
            "start": self.start,
            "end": self.end,
            "support": self.support,
        }


@dataclass(frozen=True)
class HighRiskBlockLedgerEntry:
    block_index: int
    text_sha256: str
    start: int
    end: int
    atoms: tuple[HighRiskAtom, ...]
    decision: str
    reason: str

    def to_private_dict(self) -> dict[str, Any]:
        return {
            "block_index": self.block_index,
            "text_sha256": self.text_sha256,
            "start": self.start,
            "end": self.end,
            "atoms": [atom.to_private_dict() for atom in self.atoms],
            "decision": self.decision,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class HighRiskFilterResult:
    text: str
    ledger: tuple[HighRiskBlockLedgerEntry, ...]
    removed_blocks: int
    kept_blocks: int
    all_meaningful_blocks_removed: bool

    def private_ledger(self) -> list[dict[str, Any]]:
        return [entry.to_private_dict() for entry in self.ledger]


@dataclass(frozen=True)
class _Block:
    index: int
    text: str
    start: int
    end: int


_NUMBER = r"(?:\d+(?:\.\d+)?)"
_RANGE = rf"{_NUMBER}(?:\s*[~～\-–—至]\s*{_NUMBER})?"
_DURATION_NUMBER = r"(?:\d{1,3}(?:\.\d+)?)"
_DURATION_RANGE = rf"{_DURATION_NUMBER}(?:\s*[~～\-–—至]\s*{_DURATION_NUMBER})?"
_DOSE_UNIT = r"(?:μg|µg|mcg|mg|kg|g|ml|mL|l|L|毫克|微克|克|千克|毫升|升)"
_DOSE = rf"{_RANGE}\s*{_DOSE_UNIT}(?:\s*/\s*\(?\s*(?:kg|千克)?\s*[·./]?\s*(?:d|day|天)?\s*\)?)?"

# Ordered longest/most-specific first. Composite atoms remain independent from
# their component doses, so two individually served strengths cannot authorize
# an unserved multiplication or addition.
_ATOM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "composite_operation",
        re.compile(
            rf"(?:{_DOSE}\s*(?:[×xX*]\s*{_NUMBER}|\+\s*{_DOSE})|"
            rf"{_NUMBER}\s*{_DOSE_UNIT}\s*\+\s*{_NUMBER}\s*{_DOSE_UNIT})",
            re.IGNORECASE,
        ),
    ),
    (
        "preparation_conclusion",
        re.compile(
            r"(?:因此|所以|由此)?\s*(?:可以|可|能|能够|不能|无法|不可|不宜)\s*"
            r"(?:进行)?(?:配制|调配|换算|拆分|研碎|稀释|混合|按体积量取)",
            re.IGNORECASE,
        ),
    ),
    (
        "preparation_operation",
        re.compile(r"按体积量取|稀释|混合|换算|研碎|拆分|配制|调配|折算", re.IGNORECASE),
    ),
    (
        "frequency",
        re.compile(
            rf"(?:每日|每天|每晚|每晨|每\s*{_NUMBER}\s*(?:小时|h)|"
            rf"{_NUMBER}\s*(?:日|天)\s*){_NUMBER}\s*次|"
            rf"每\s*(?:日|天|周|月)\s*{_NUMBER}\s*次|"
            rf"(?:一日|1日)\s*{_NUMBER}\s*次|"
            r"(?:每日|每天|每晚|每晨)\s*(?:一次|两次|三次)",
            re.IGNORECASE,
        ),
    ),
    (
        "dose_escalation",
        re.compile(
            r"(?:(?:双|两|[2-9])\s*倍|加倍|倍增)(?:的)?(?:剂量|用量)|"
            r"(?:剂量|用量)(?:加倍|倍增)",
            re.IGNORECASE,
        ),
    ),
    (
        "administration_time_interval",
        re.compile(
            rf"(?:早餐|早饭|午餐|午饭|晚餐|晚饭|睡前|晨起|空腹|餐前|餐后)"
            rf"(?:前|后)?\s*{_RANGE}\s*(?:分钟|min|小时|h)",
            re.IGNORECASE,
        ),
    ),
    (
        "administration_time",
        re.compile(
            r"(?:早餐|早饭|午餐|午饭|晚餐|晚饭|睡前|晨起|空腹|餐前|餐后)"
            r"(?:前|后)?(?:\s*(?:和|及|与|、)\s*(?:早餐|早饭|午餐|午饭|晚餐|晚饭|睡前|晨起|空腹|餐前|餐后)(?:前|后)?)?",
            re.IGNORECASE,
        ),
    ),
    (
        "duration",
        re.compile(
            rf"(?<!\d){_DURATION_RANGE}\s*(?:天|日|周|个月|月|年)(?:疗程)?"
            rf"(?!\s*{_NUMBER}\s*次)",
            re.IGNORECASE,
        ),
    ),
    (
        "route",
        re.compile(
            r"口服|静脉滴注|静滴|静脉注射|肌内注射|肌肉注射|皮下注射|舌下含服|"
            r"吸入|外用|鼻饲|经胃管|直肠给药",
            re.IGNORECASE,
        ),
    ),
    (
        "formulation",
        re.compile(
            r"干混悬剂|混悬剂|颗粒剂|胶囊剂?|片剂|注射液|口服液|溶液剂|散剂|滴丸|"
            r"肠溶片|缓释片|控释片",
            re.IGNORECASE,
        ),
    ),
    (
        "numeric_threshold",
        re.compile(
            rf"(?:至少|不超过|不低于|高于|低于|大于|小于|不少于|不多于|≥|≤|>|<|＞|＜|≧|≦)\s*"
            rf"{_NUMBER}\s*(?:%|％|{_DOSE_UNIT})?|{_NUMBER}\s*(?:%|％)",
            re.IGNORECASE,
        ),
    ),
    ("dose", re.compile(_DOSE, re.IGNORECASE)),
)

_SENTENCE_BOUNDARY = re.compile(r"[。！？!?]|\.(?:[ \t]+|$)")
_CITATION_ONLY = re.compile(
    r"^\s*(?:依据|来源|参考|引用)?\s*[:：]?\s*(?:《[^》]+》|\[[^\]]+\])"
    r"(?:\s*第?\s*\d+\s*页)?[。.!！]?\s*$",
    re.IGNORECASE,
)
_TRAILING_NOTICES = (
    AI_INFERENCE_NOTICE,
    KB_UNVERIFIED_FALLBACK_NOTICE,
    PARTIAL_FILTER_NOTICE,
    ALL_FILTERED_NOTICE,
)


def _normalized(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold()
    text = re.sub(r"[～~–—至]", "-", text)
    text = re.sub(r"[×x*]", "x", text)
    text = re.sub(r"[，,；;：:。！？!?、'\"“”‘’（）()\[\]{}]", "", text)
    return re.sub(r"\s+", "", text)


def _strip_filter_notices(value: str) -> str:
    text = value.rstrip()
    changed = True
    while changed:
        changed = False
        for notice in _TRAILING_NOTICES:
            if text.endswith(notice):
                text = text[: -len(notice)].rstrip()
                changed = True
    return text


def _split_blocks(text: str) -> tuple[_Block, ...]:
    blocks: list[_Block] = []
    index = 0
    line_start = 0
    for raw_line in text.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        if line.strip():
            cursor = 0
            for match in _SENTENCE_BOUNDARY.finditer(line):
                if (
                    match.group(0).startswith(".")
                    and re.fullmatch(r"\s*\d+", line[cursor : match.start()])
                ):
                    continue
                end = match.end()
                segment = line[cursor:end]
                if segment.strip():
                    start_offset = line_start + cursor
                    blocks.append(_Block(index, segment, start_offset, line_start + end))
                    index += 1
                cursor = end
            if line[cursor:].strip():
                start_offset = line_start + cursor
                blocks.append(_Block(index, line[cursor:], start_offset, line_start + len(line)))
                index += 1
        line_start += len(raw_line)
    if line_start < len(text) and text[line_start:].strip():
        blocks.append(_Block(index, text[line_start:], line_start, len(text)))
    return tuple(blocks)


def _find_atoms(text: str) -> list[tuple[str, str, int, int]]:
    found: list[tuple[str, str, int, int]] = []
    seen: set[tuple[str, int, int]] = set()
    for category, pattern in _ATOM_PATTERNS:
        for match in pattern.finditer(text):
            prefix = text[max(0, match.start() - 32) : match.start()]
            if re.search(
                r"(?:document|doc|chunk|token)(?:[ _-]?id)?[\s_:#-]*$",
                prefix,
                re.IGNORECASE,
            ):
                continue
            key = (category, match.start(), match.end())
            if key in seen:
                continue
            seen.add(key)
            found.append((match.group(0), category, match.start(), match.end()))
    found.sort(key=lambda item: (item[2], -(item[3] - item[2]), item[1]))
    return found


def accepted_source_excerpts(knowledge_grounding: Mapping[str, Any] | None) -> tuple[str, ...]:
    if not isinstance(knowledge_grounding, Mapping):
        return ()
    sources = knowledge_grounding.get("sources")
    if not isinstance(sources, list):
        return ()
    excerpts: list[str] = []
    for source in sources:
        if not isinstance(source, Mapping):
            continue
        excerpt = source.get("excerpt")
        if isinstance(excerpt, str) and excerpt.strip():
            excerpts.append(excerpt)
    return tuple(excerpts)


def _support_for_atom(atom: str, *, normalized_question: str, normalized_excerpts: Sequence[str]) -> str:
    normalized_atom = _normalized(atom)
    if normalized_atom and normalized_atom in normalized_question:
        return "user_supplied_atom"
    if normalized_atom and any(normalized_atom in excerpt for excerpt in normalized_excerpts):
        return "accepted_source_excerpt"
    return "unsupported"


def _is_meaningful(text: str) -> bool:
    cleaned = re.sub(r"^[\s>*#\-+\d.)、]+", "", text).strip()
    return bool(cleaned) and _CITATION_ONLY.fullmatch(cleaned) is None


def filter_kb_high_risk_blocks(
    text: str,
    *,
    user_question: str,
    accepted_excerpts: Iterable[str],
    inference_notice: str = AI_INFERENCE_NOTICE,
) -> HighRiskFilterResult:
    """Return balanced text plus a private deterministic decision ledger."""

    raw_text = str(text or "")
    if raw_text.rstrip().endswith(inference_notice):
        return HighRiskFilterResult(
            text=raw_text.rstrip(),
            ledger=(),
            removed_blocks=0,
            kept_blocks=0,
            all_meaningful_blocks_removed=ALL_FILTERED_NOTICE in raw_text,
        )
    original = _strip_filter_notices(raw_text)
    blocks = _split_blocks(original)
    normalized_question = _normalized(str(user_question or ""))
    normalized_excerpts = tuple(
        normalized
        for normalized in (_normalized(str(item or "")) for item in accepted_excerpts)
        if normalized
    )
    ledger: list[HighRiskBlockLedgerEntry] = []
    kept: list[_Block] = []
    removed = 0

    for block in blocks:
        atoms: list[HighRiskAtom] = []
        for atom_text, category, start, end in _find_atoms(block.text):
            atoms.append(
                HighRiskAtom(
                    text=atom_text,
                    category=category,
                    start=block.start + start,
                    end=block.start + end,
                    support=_support_for_atom(
                        atom_text,
                        normalized_question=normalized_question,
                        normalized_excerpts=normalized_excerpts,
                    ),
                )
            )
        unsupported = [atom for atom in atoms if atom.support == "unsupported"]
        if unsupported:
            decision = "removed"
            reason = "unsupported_high_risk_atom"
            removed += 1
        else:
            decision = "kept"
            reason = "no_high_risk_atom" if not atoms else "all_high_risk_atoms_covered"
            kept.append(block)
        ledger.append(
            HighRiskBlockLedgerEntry(
                block_index=block.index,
                text_sha256=hashlib.sha256(block.text.encode("utf-8")).hexdigest(),
                start=block.start,
                end=block.end,
                atoms=tuple(atoms),
                decision=decision,
                reason=reason,
            )
        )

    meaningful_kept = any(_is_meaningful(block.text) for block in kept)
    meaningful_original = any(_is_meaningful(block.text) for block in blocks)
    all_meaningful_removed = bool(removed and meaningful_original and not meaningful_kept)

    if all_meaningful_removed:
        final_text = ALL_FILTERED_NOTICE
    elif removed:
        final_text = "\n\n".join(block.text.strip() for block in kept if block.text.strip())
        final_text = "\n\n".join(part for part in (final_text, PARTIAL_FILTER_NOTICE) if part)
    else:
        final_text = original.rstrip()
    final_text = "\n\n".join(part for part in (final_text, inference_notice) if part)

    return HighRiskFilterResult(
        text=final_text,
        ledger=tuple(ledger),
        removed_blocks=removed,
        kept_blocks=len(kept),
        all_meaningful_blocks_removed=all_meaningful_removed,
    )
