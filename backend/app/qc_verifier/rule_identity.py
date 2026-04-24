"""Rule identity helpers for Chart QC verifier logic."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any


ER_34_RULE_CODES: frozenset[str] = frozenset({"ER-34"})


def _as_nonempty_text(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def _iter_trigger_conditions(finding: dict[str, Any]) -> Iterable[dict[str, Any]]:
    trigger_conditions = finding.get("trigger_conditions")
    if isinstance(trigger_conditions, dict):
        yield trigger_conditions
        return
    if isinstance(trigger_conditions, list):
        for item in trigger_conditions:
            if isinstance(item, dict):
                yield item


def get_rule_code_candidates(finding: dict[str, Any]) -> list[str]:
    """Return explicit rule/checkpoint identifiers carried by a finding.

    Current platform findings use ``_checkpoint_id`` and
    ``trigger_conditions[].checkpoint_id``. Other fields are kept as
    forward-compatible aliases only. Candidate order is for audit/debug output;
    ER-34 detection checks membership, not priority.
    """
    candidates: list[str] = []

    for key in ("_checkpoint_id", "rule_code", "rule_id", "checkpoint_id"):
        value = _as_nonempty_text(finding.get(key))
        if value:
            candidates.append(value)

    for trigger in _iter_trigger_conditions(finding):
        for key in ("checkpoint_id", "rule_code", "rule_id"):
            value = _as_nonempty_text(trigger.get(key))
            if value:
                candidates.append(value)

    return candidates


def is_er34_finding(finding: dict[str, Any]) -> bool:
    return any(candidate in ER_34_RULE_CODES for candidate in get_rule_code_candidates(finding))
