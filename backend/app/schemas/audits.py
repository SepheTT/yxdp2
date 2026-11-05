from __future__ import annotations

from typing import Optional

from pydantic import BaseModel


class AuditListItem(BaseModel):
    run_id: str
    case_id: str
    skill_version: list[str]
    kb_snapshot_id: str
    model_name: str
    prompt_hash: Optional[str] = None
    retrieval_trace_id: Optional[str] = None
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    status: str
    finding_count: int
    linked_finding_count: int = 0
    evidence_link_rate: Optional[float] = None
    insufficient_judgement_count: int = 0
    error_type: Optional[str] = None
