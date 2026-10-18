"""Helpers for removing internal model-only markup from user-visible text."""

from __future__ import annotations

import re

_THINK_BLOCK_RE = re.compile(r"<think>[\s\S]*?</think>")
_INTERNAL_TOOL_SECTION_RE = re.compile(
    r"<\|tool_calls_section_begin\|>[\s\S]*?(?:<\|tool_calls_section_end\|>|$)"
)
_INTERNAL_TOOL_CALL_RE = re.compile(
    r"<\|tool_call_begin\|>[\s\S]*?(?:<\|tool_call_end\|>|$)"
)
_INTERNAL_TOOL_ARGUMENT_RE = re.compile(
    r"<\|tool_call_argument_begin\|>[\s\S]*?(?:<\|tool_call_argument_end\|>|$)"
)
_INTERNAL_TOOL_TAG_RE = re.compile(
    r"<\|(?:tool_call_begin|tool_call_end|tool_call_argument_begin|tool_call_argument_end"
    r"|tool_calls_section_begin|tool_calls_section_end|tool_sep)[^>]*\|>"
)
_FULLWIDTH_DSML_TOOL_CALLS_RE = re.compile(
    r"<\s*｜｜\s*DSML\s*｜｜\s*[a-z_]*\s*calls\s*>[\s\S]*?"
    r"(?:</\s*｜｜\s*DSML\s*｜｜\s*[a-z_]*\s*calls\s*>|$)",
    re.IGNORECASE,
)
_FULLWIDTH_DSML_INVOKE_RE = re.compile(
    r"<\s*｜｜\s*DSML\s*｜｜\s*invoke\b[^>]*>[\s\S]*?"
    r"(?:</\s*｜｜\s*DSML\s*｜｜\s*invoke\s*>|$)",
    re.IGNORECASE,
)
_FULLWIDTH_DSML_TAG_RE = re.compile(
    r"</?\s*｜｜\s*DSML\s*｜｜\s*(?:[a-z_]*\s*calls|invoke|parameter)\b[^>]*>",
    re.IGNORECASE,
)


def strip_internal_tool_markup(text: str) -> str:
    """Remove tool-call control markup accidentally emitted in model content."""
    cleaned = text or ""
    cleaned = _FULLWIDTH_DSML_TOOL_CALLS_RE.sub("", cleaned)
    cleaned = _FULLWIDTH_DSML_INVOKE_RE.sub("", cleaned)
    cleaned = _FULLWIDTH_DSML_TAG_RE.sub("", cleaned)
    cleaned = _INTERNAL_TOOL_SECTION_RE.sub("", cleaned)
    cleaned = _INTERNAL_TOOL_CALL_RE.sub("", cleaned)
    cleaned = _INTERNAL_TOOL_ARGUMENT_RE.sub("", cleaned)
    cleaned = _INTERNAL_TOOL_TAG_RE.sub("", cleaned)
    return cleaned


def sanitize_llm_text(text: str, *, strip_think: bool = True) -> str:
    """Remove internal markup from model text before showing it to users."""
    cleaned = text or ""
    if strip_think:
        cleaned = _THINK_BLOCK_RE.sub("", cleaned)
    cleaned = strip_internal_tool_markup(cleaned)
    if strip_think:
        idx = cleaned.find("<think>")
        if idx != -1:
            cleaned = cleaned[:idx]
    return cleaned
