"""Permanent ban on MiniMax-M2.7 and MiniMax provider endpoints.

Project rule: MiniMax-M2.7 must never be selected, routed to, configured as an
available model, or silently retained. A configuration that names it is a hard
error reported at the earliest trigger point -- never a silent substitution.

This module is the single source of truth for that ban. Every enforcement point
imports from here rather than re-declaring markers, so widening the ban is a
one-file change.

Kept free of intra-app imports so ``app.core.config`` can use it without an
import cycle (``app.llm.*`` and ``app.services.*`` already import config).
"""

from __future__ import annotations

# Model-level ban: M2.7 specifically.
FORBIDDEN_MODEL_MARKERS = ("minimax-m2.7", "minimax_m2.7", "minimax m2.7")

# Provider-level ban: any MiniMax-hosted endpoint.
FORBIDDEN_API_BASE_MARKER = "minimax"

REPLACEMENT_HINT = "deepseek-v4-flash / qwen3.6-27b"


class ForbiddenModelError(RuntimeError):
    """Raised when a banned model or provider endpoint is configured or resolved."""


def is_forbidden_model(*values: object) -> bool:
    """True if any supplied identity fragment names MiniMax-M2.7."""
    for value in values:
        text = str(value or "").casefold()
        if any(marker in text for marker in FORBIDDEN_MODEL_MARKERS):
            return True
    return False


def is_forbidden_api_base(value: object) -> bool:
    """True if the endpoint points at MiniMax."""
    return FORBIDDEN_API_BASE_MARKER in str(value or "").casefold()


def assert_model_allowed(*values: object, where: str) -> None:
    if is_forbidden_model(*values):
        shown = ", ".join(repr(str(v)) for v in values if str(v or "").strip())
        raise ForbiddenModelError(
            f"MiniMax-M2.7 is permanently banned in this project; refused at {where} ({shown}). "
            f"Configure a non-M2.7 model such as {REPLACEMENT_HINT}."
        )


def assert_api_base_allowed(value: object, *, where: str) -> None:
    if is_forbidden_api_base(value):
        raise ForbiddenModelError(
            f"MiniMax provider endpoints are permanently banned in this project; "
            f"refused at {where} ({str(value)!r})."
        )
