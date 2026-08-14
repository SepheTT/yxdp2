"""High-confidence structural question hints.

This classifier is only an early routing hint.  The safety boundary lives in
``document_structural_qa_adapter``: exact matrix/graph execution plus a second
guard that rejects structural sources selected by prose RAG.
"""
from __future__ import annotations

import re


TABLE_QUESTION_RE = re.compile(r"表格|表中|表内|第\s*[一二三四五六七八九十0-9]+\s*表|单元格|行列|哪一列|哪一行|源表.*空白|空白格|矩阵")
FLOW_QUESTION_RE = re.compile(r"流程图|箭头|分支|路径|节点|流转|决策框|如果.*(然后|下一步)|先.*再.*(处理|进入)")


def classify_structural_question(question: str) -> str | None:
    text = str(question or "").strip()
    if not text:
        return None
    if FLOW_QUESTION_RE.search(text):
        return "flow_path"
    if TABLE_QUESTION_RE.search(text):
        return "table_matrix"
    return None


__all__ = ["classify_structural_question"]
