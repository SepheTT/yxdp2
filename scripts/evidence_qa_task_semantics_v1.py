#!/usr/bin/env python3
"""Score evidence-QA task completion from explicit adjudication facts.

This module deliberately does not infer meaning from keywords or exact strings.
An independent human or sealed evaluator supplies the semantic facts; this
function only composes them with protocol and publication gates.
"""
from __future__ import annotations

from typing import Any


REQUIRED_FACT_KEYS = {
    "protocol_valid",
    "publication_integrity",
    "required_subquestions_answered",
    "necessary_evidence_complete",
    "conclusions_supported",
    "source_attribution_correct",
    "scope_within_evidence",
    "cross_document_relation_correct",
}


def score_task_semantics(*, rubric: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    missing = sorted(REQUIRED_FACT_KEYS - set(facts))
    if missing:
        return {
            "schema_version": "evidence-qa-task-semantics-score/v1",
            "verified": False,
            "task_complete": False,
            "missing_facts": missing,
            "failed_dimensions": ["evidence_missing"],
        }
    if rubric.get("schema_version") != "evidence-qa-task-semantics-rubric/v1":
        raise ValueError("task_semantics_rubric_version_invalid")
    dimensions = {
        key: facts.get(key) is True
        for key in sorted(REQUIRED_FACT_KEYS)
    }
    failed = [key for key, value in dimensions.items() if not value]
    return {
        "schema_version": "evidence-qa-task-semantics-score/v1",
        "verified": True,
        "task_complete": not failed,
        "missing_facts": [],
        "failed_dimensions": failed,
        "dimensions": dimensions,
        "diagnostic": {
            "answered_subquestions": list(facts.get("answered_subquestions") or []),
            "used_unit_ids": list(facts.get("used_unit_ids") or []),
            "related_but_optional_unit_ids": list(
                facts.get("related_but_optional_unit_ids") or []
            ),
            "unsupported_or_irrelevant_unit_ids": list(
                facts.get("unsupported_or_irrelevant_unit_ids") or []
            ),
            "adjudication_status": str(facts.get("adjudication_status") or "unknown"),
        },
    }
