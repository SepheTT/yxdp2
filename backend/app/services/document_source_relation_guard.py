"""Detect a lost alternative connector in otherwise copied source wording.

This is a narrow textual publication check, not a semantic entailment model.
Comparison normalization never changes evidence, citations or published text.
"""
from __future__ import annotations

from difflib import SequenceMatcher
import re
import unicodedata
from typing import Any


class SourceChoiceRelationError(ValueError):
    def __init__(self, issues: list[dict[str, Any]]):
        super().__init__("limited_explanation_source_choice_changed")
        self.diagnostic = {"check": "copied_source_choice/v1", "issues": issues}


def _comparison(text: str) -> tuple[str, list[int]]:
    chars, offsets = [], []
    for index, char in enumerate(text):
        for normalized in unicodedata.normalize("NFKC", char):
            if not normalized.isspace() and normalized not in "*`":
                chars.append(normalized)
                offsets.append(index)
    return "".join(chars), offsets


def _sentence(text: str, offset: int) -> str:
    start = max((text.rfind(mark, 0, offset) for mark in "。；;!?！？\n"), default=-1) + 1
    ends = [index for mark in "。；;!?！？\n" if (index := text.find(mark, offset)) >= 0]
    return text[start:min(ends) if ends else len(text)]


def _raw_span(text: str, offsets: list[int], start: int, end: int) -> dict[str, Any]:
    first, last = offsets[start], offsets[end - 1] + 1
    return {"start": first, "end": last, "text": text[first:last]}


def source_choice_issues(candidate: dict[str, Any], units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only compare each segment with its own cited, complete original units.

    A changed connector must have at least four identical letters/digits on
    BOTH sides. Lists explicitly presented as alternatives or negated claims
    are outside this check. General paraphrases remain the reviewer's task.
    """
    by_ref = {unit["unit_ref"]: unit for unit in units}
    issues = []
    for segment in candidate["segments"]:
        target_text = segment["text"]
        target, target_offsets = _comparison(target_text)
        cited = [by_ref[ref] for ref in segment["evidence_unit_refs"] if ref in by_ref]
        comparisons = [(unit, *_comparison(unit["text"])) for unit in cited]
        for unit, source, source_offsets in comparisons:
            if "或" not in source:
                continue
            ops = SequenceMatcher(a=source, b=target, autojunk=False).get_opcodes()
            for index, (kind, a, b, c, d) in enumerate(ops):
                if (kind != "replace" or source[a:b] not in {"或", "或者"}
                        or target[c:d] not in {"、", ",", "和", "及", "以及", "并", "并且", "且"}
                        or index == 0 or index + 1 == len(ops)):
                    continue
                before, after = ops[index - 1], ops[index + 1]
                if before[0] != "equal" or after[0] != "equal":
                    continue
                left = source[max(before[1], a - 24):a]
                right = source[b:min(after[2], b + 24)]
                if min(sum(ch.isalnum() for ch in part) for part in (left, right)) < 4:
                    continue
                sentence = _sentence(target_text, target_offsets[c])
                # These statements do not assert that both options are required.
                if re.search(r"任选|任一|二选一|选择其一|可选择|可选|选项|并非|不是|并不|不意味着|不代表|而非", sentence):
                    continue
                copied = left + target[c:d] + right
                if any(copied in other for _, other, _ in comparisons):
                    continue
                issues.append({
                    "segment_id": segment["segment_id"], "unit_ref": unit["unit_ref"],
                    "source_connector": source[a:b], "candidate_connector": target[c:d],
                    "source_span": _raw_span(unit["text"], source_offsets, a - len(left), b + len(right)),
                    "candidate_span": _raw_span(target_text, target_offsets, c - len(left), d + len(right)),
                })
    return issues


def require_source_choices(candidate: dict[str, Any], units: list[dict[str, Any]]) -> None:
    issues = source_choice_issues(candidate, units)
    if issues:
        raise SourceChoiceRelationError(issues)
