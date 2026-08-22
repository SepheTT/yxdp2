"""Deterministic per-turn tool narrowing for the hidden Default Agent."""
from __future__ import annotations

import re
from typing import Any


KB_TERMINAL_TOOL_NAME = "answer_from_kb"

_KNOWLEDGE_SIGNALS = re.compile(
    r"(?:指南|共识|文献|论文|知识库|资料|原文|出处|证据|比较|对比|差异|"
    r"患者|儿童|老年|疾病|诊断|治疗|用药|药物|剂量|疗程|不良反应|禁忌|"
    r"疫苗|报销|门诊|指标|阈值|标准|方案|推荐|风险|并发症|PPI|pH|RSI|RFS)",
    re.IGNORECASE,
)


def is_default_agent_kb_turn(
    question: Any,
    dispatch_context: dict[str, Any] | None = None,
) -> bool:
    """Return whether this turn must use the evidence-terminal KB path.

    Explicit document/KB context is authoritative. Otherwise the classifier is
    intentionally conservative and deterministic: it identifies evidence-
    seeking clinical/document questions, not arbitrary conversational turns.
    """
    context = dispatch_context if isinstance(dispatch_context, dict) else {}
    kb_scope = context.get("kb_scope")
    if isinstance(kb_scope, dict) and any(kb_scope.get(key) for key in ("doc_ids", "collection_ids")):
        return True
    if context.get("runtime_file_ids"):
        return True
    if isinstance(context.get("document_context"), dict):
        return True
    text = str(question or "").strip()
    return bool(text and _KNOWLEDGE_SIGNALS.search(text))


def allowed_default_agent_tool_names(
    *,
    question: Any,
    dispatch_context: dict[str, Any] | None,
    all_tool_names: list[str],
) -> list[str]:
    if is_default_agent_kb_turn(question, dispatch_context):
        return [KB_TERMINAL_TOOL_NAME]
    return list(dict.fromkeys(str(name) for name in all_tool_names if str(name)))
