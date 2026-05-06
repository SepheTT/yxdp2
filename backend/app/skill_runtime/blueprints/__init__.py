from __future__ import annotations

from typing import Any

from app.skill_runtime.blueprints.inpatient_medication_record import BLUEPRINT as INPATIENT_MEDICATION_RECORD
from app.skill_runtime.blueprints.medication_reconciliation import BLUEPRINT as MEDICATION_RECONCILIATION
from app.skill_runtime.blueprints.medication_review_report import BLUEPRINT as MEDICATION_REVIEW_REPORT
from app.skill_runtime.blueprints.treatment_plan_assessment import BLUEPRINT as TREATMENT_PLAN_ASSESSMENT

BLUEPRINT_REGISTRY: dict[str, dict[str, Any]] = {
    str(item["artifact_kind"]): item
    for item in (
        INPATIENT_MEDICATION_RECORD,
        MEDICATION_REVIEW_REPORT,
        TREATMENT_PLAN_ASSESSMENT,
        MEDICATION_RECONCILIATION,
    )
}


def get_blueprint(artifact_kind: str) -> dict[str, Any] | None:
    item = BLUEPRINT_REGISTRY.get(str(artifact_kind or "").strip())
    return dict(item) if item else None


def list_blueprints() -> list[dict[str, Any]]:
    return [dict(item) for item in BLUEPRINT_REGISTRY.values()]
