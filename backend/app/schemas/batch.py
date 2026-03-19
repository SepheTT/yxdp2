from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field


class BatchReviewRequest(BaseModel):
    """Request to create multiple reviews at once."""
    file_ids: list[str]
    case_name_prefix: str = "批量分析"
    patient_id_masked: str = ""
    source_type: Literal["outpatient", "inpatient", "other"] = "other"
    visit_date: Optional[date] = None
    skill_ids: list[str] = Field(default_factory=list)
    review_types: Optional[list[str]] = None  # deprecated — kept for backward compat
    patient_context: dict = Field(default_factory=dict)
    runtime_options: dict = Field(default_factory=lambda: {
        "strict_mode": True,
        "evidence_detail_level": "full",
        "allow_insufficient_judgement": True,
        "allow_case_only": False,
        "strict_high_risk_gate": True,
        "cross_bucket_dedup": True,
    })


class BatchReviewItem(BaseModel):
    file_id: str
    run_id: str
    status: str


class BatchReviewResponse(BaseModel):
    batch_id: str
    total: int
    items: list[BatchReviewItem]
