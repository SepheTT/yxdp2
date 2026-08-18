"""High-confidence structural question hints.

This classifier is only an early routing hint.  The safety boundary lives in
``document_structural_qa_adapter``: exact matrix/graph execution plus a second
guard that rejects structural sources selected by prose RAG.
"""
from __future__ import annotations

import re

from app.services.document_structural_receipt_service import (
    STRUCTURAL_RESULT_VERSION,
    StructuralReceiptError,
    validate_structural_receipt,
)


TABLE_QUESTION_RE = re.compile(r"表格|表中|表内|第\s*[一二三四五六七八九十0-9]+\s*表|单元格|行列|哪一列|哪一行|源表.*空白|空白格|矩阵")
FLOW_QUESTION_RE = re.compile(r"流程图|箭头|分支|路径|节点|流转|决策框|如果.*(然后|下一步)|先.*再.*(处理|进入)")
EXHAUSTIVE_RE = re.compile(r"全部|所有|完整|逐条|逐项|列出|包括哪些|有哪些")
SECTION_RE = re.compile(
    r"第\s*[一二三四五六七八九十百0-9]+\s*(?:章|节)|章节|【[^】]{1,40}】|\[[^\]]{1,40}\]"
)
LIST_RE = re.compile(r"条目|清单|列表|要点|适应证|适应症|禁忌证|禁忌症|注意事项|推荐意见")
COMPLETENESS_CLAIM_RE = re.compile(
    r"全部|完整(?:内容|清单|列表|如下|列出)?|仅有这些|只有这些|仅包括|以上(?:就是|为)?所有|"
    r"除此之外(?:没有|无)|无一遗漏|complete\s+list|all\s+(?:items|results)",
    re.IGNORECASE,
)


class StructuralAnswerGuardError(ValueError):
    pass


def classify_structural_question(question: str) -> str | None:
    text = str(question or "").strip()
    if not text:
        return None
    if FLOW_QUESTION_RE.search(text):
        return "flow_path"
    if TABLE_QUESTION_RE.search(text):
        return "table_matrix"
    if EXHAUSTIVE_RE.search(text) and SECTION_RE.search(text):
        return "section_enumeration"
    if EXHAUSTIVE_RE.search(text) and LIST_RE.search(text):
        return "list_enumeration"
    return None


def requests_structural_exhaustiveness(question: str) -> bool:
    return bool(EXHAUSTIVE_RE.search(str(question or "")))


def assert_structural_completeness_language(
    answer_text: str,
    structural_result: dict | None,
) -> None:
    """Reject exhaustive wording unless a valid complete receipt proves it."""
    if not COMPLETENESS_CLAIM_RE.search(str(answer_text or "")):
        return
    if (
        not isinstance(structural_result, dict)
        or str(structural_result.get("contract_version") or "") != STRUCTURAL_RESULT_VERSION
        or not bool(structural_result.get("complete"))
        or not isinstance(structural_result.get("receipt"), dict)
    ):
        raise StructuralAnswerGuardError("structural_completeness_receipt_required")
    receipt = structural_result["receipt"]
    try:
        validate_structural_receipt(receipt)
    except StructuralReceiptError as exc:
        raise StructuralAnswerGuardError("structural_completeness_receipt_invalid") from exc
    if (
        receipt.get("receipt_mode") != "exhaustive"
        or not bool(receipt.get("expected_set_enumerated"))
        or not bool(receipt.get("complete"))
    ):
        raise StructuralAnswerGuardError("structural_completeness_receipt_required")


__all__ = [
    "StructuralAnswerGuardError",
    "assert_structural_completeness_language",
    "classify_structural_question",
    "requests_structural_exhaustiveness",
]
