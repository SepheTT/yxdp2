"""Centralized mapping for education-style artifact kinds.

Education units carry two parallel naming conventions: the reasoning unit's
``unit_type`` ("education") and the artifact contract's ``artifact_kind``
("pharma_education_card"). Both runtime artifact persistence (artifacts.py)
and skill-version artifact synthesis (graph/nodes/load_skill_version.py) need
to translate between them. Keeping the mapping here means adding a new
education-style artifact kind only requires editing one place.
"""

from __future__ import annotations

EDUCATION_UNIT_TYPE = "education"
EDUCATION_ARTIFACT_KIND = "pharma_education_card"
EDUCATION_CAPABILITY_TYPE = "pharma_education"

SUMMARY_UNIT_TYPE = "summary"
SUMMARY_ARTIFACT_KIND = "case_summary"

DEFAULT_ARTIFACT_KIND = "review_artifact"

EDUCATION_ARTIFACT_KINDS: frozenset[str] = frozenset({EDUCATION_ARTIFACT_KIND})

UNIT_TYPE_TO_ARTIFACT_KIND: dict[str, str] = {
    EDUCATION_UNIT_TYPE: EDUCATION_ARTIFACT_KIND,
    SUMMARY_UNIT_TYPE: SUMMARY_ARTIFACT_KIND,
}


def is_education_artifact(
    artifact_kind: str | None = None,
    unit_type: str | None = None,
) -> bool:
    if artifact_kind and artifact_kind in EDUCATION_ARTIFACT_KINDS:
        return True
    if unit_type and unit_type == EDUCATION_UNIT_TYPE:
        return True
    return False


def unit_type_for_artifact_kind(artifact_kind: str | None) -> str:
    if artifact_kind and artifact_kind in EDUCATION_ARTIFACT_KINDS:
        return EDUCATION_UNIT_TYPE
    return SUMMARY_UNIT_TYPE


def artifact_kind_for_unit_type(
    unit_type: str | None,
    default: str = "",
) -> str:
    if not unit_type:
        return default
    return UNIT_TYPE_TO_ARTIFACT_KIND.get(unit_type, default)
