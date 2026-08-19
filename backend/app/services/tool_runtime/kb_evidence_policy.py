from __future__ import annotations

from typing import Any

from app.retrieval.query_priority_terms import DOSAGE_INTENT_RE


DOSAGE_RETRIEVAL_FAILED_TEXT = (
    "⚠️ 知识库检索失败，暂不能提供可核验的具体用药剂量。"
    "请稍后重新提问或人工查阅指南。"
)
DOSAGE_EVIDENCE_NOT_FOUND_TEXT = (
    "⚠️ 知识库中未找到可核验的具体用药剂量，暂不能提供具体剂量建议。"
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
        if DOSAGE_INTENT_RE.search(str(event.get("query") or ""))
    ]
    if not dosage_events:
        return str(output_text or "")
    successful_events = [
        event
        for event in dosage_events
        if event.get("status") == "success" and bool(event.get("results"))
    ]
    if any(event.get("dosage_evidence_sufficient") is True for event in successful_events):
        return str(output_text or "")
    if any("dosage_evidence_sufficient" not in event for event in successful_events):
        # Historical and transition-period audit rows predate the host-side
        # sufficiency bit. Preserve their previous interpretation rather than
        # retroactively blocking already-produced answers.
        return str(output_text or "")
    if successful_events:
        return DOSAGE_EVIDENCE_NOT_FOUND_TEXT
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
