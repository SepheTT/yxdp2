"""Pure projection helpers for the public result sent back to an agent model."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any


def normalize_public_tool_result_control(
    payload: dict[str, Any],
    *,
    capability_selection_terminal_reasons: Collection[str] = (),
) -> dict[str, Any]:
    """Return the idempotent public control projection used by the executor."""

    result = dict(payload)
    terminal_reason = str(result.get("terminal_reason") or "")
    if result.get("terminal") is True:
        result["control"] = (
            "request_user_selection"
            if terminal_reason in capability_selection_terminal_reasons
            else "terminate"
        )
    else:
        result["control"] = "continue"
    return result
