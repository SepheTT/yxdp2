from __future__ import annotations

import re
from typing import Any


DOSAGE_RETRIEVAL_FAILED_TEXT = (
    "⚠️ 知识库检索失败，暂不能提供可核验的具体用药剂量。"
    "请稍后重新提问或人工查阅指南。"
)
DOSAGE_EVIDENCE_NOT_FOUND_TEXT = (
    "⚠️ 知识库中未找到可核验的具体用药剂量，暂不能提供具体剂量建议。"
)

_DOSAGE_INTENT_RE = re.compile(
    r"(?:用法用量|剂量|用量|mg\s*/\s*kg|\bdosage\b|\bdose\b)",
    re.IGNORECASE,
)


def enforce_dosage_evidence_policy(
    output_text: str,
    audit_events: list[dict[str, Any]] | None,
) -> str:
    """Block model-authored dosage when a new retrieval receipt proves no evidence.

    Historical audit rows have no ``retrieval_status`` and intentionally retain
    their old interpretation. This helper is shared by the live runtime and the
    asynchronous finalizer so the persisted answer cannot diverge.
    """
    events = [event for event in (audit_events or []) if isinstance(event, dict)]
    dosage_events = [
        event
        for event in events
        if _DOSAGE_INTENT_RE.search(str(event.get("query") or ""))
    ]
    if not dosage_events:
        return str(output_text or "")
    if any(
        event.get("status") == "success" and bool(event.get("results"))
        for event in dosage_events
    ):
        return str(output_text or "")
    if any(
        event.get("status") == "error"
        for event in dosage_events
    ):
        return DOSAGE_RETRIEVAL_FAILED_TEXT
    if any(
        event.get("status") == "empty"
        and event.get("retrieval_status") == "complete"
        for event in dosage_events
    ):
        return DOSAGE_EVIDENCE_NOT_FOUND_TEXT
    return str(output_text or "")
