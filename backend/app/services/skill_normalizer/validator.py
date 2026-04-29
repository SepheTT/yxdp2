from __future__ import annotations

from typing import Any, Dict, List, Union

from .models import ALLOWED_FACT_PATHS, ALLOWED_SECTION_NAMES, BlueprintDraft


def _as_payload(draft: Union[BlueprintDraft, Dict[str, Any]]) -> Dict[str, Any]:
    if isinstance(draft, BlueprintDraft):
        return draft.model_dump(mode="python")
    return dict(draft or {})


def validate(draft: Union[BlueprintDraft, Dict[str, Any]]) -> List[str]:
    payload = _as_payload(draft)
    issues: List[str] = []

    review_goal = str(payload.get("review_goal") or "").strip()
    if not review_goal:
        issues.append("review_goal_missing")

    clinical_lines = payload.get("clinical_lines") or []
    if not clinical_lines:
        issues.append("clinical_lines_empty")
        return issues

    for idx, raw_line in enumerate(clinical_lines):
        if not isinstance(raw_line, dict):
            issues.append(f"clinical_line[{idx}].invalid_shape")
            continue

        line_name = str(raw_line.get("name") or f"line_{idx + 1}").strip()
        judge = str(raw_line.get("judge") or "").strip()
        if len(judge) < 10:
            issues.append(f"clinical_line[{line_name}].judge_too_short")
        if len(judge) > 500:
            issues.append(f"clinical_line[{line_name}].judge_too_long")

        sections_required = raw_line.get("sections_required") or []
        if not sections_required:
            issues.append(f"clinical_line[{line_name}].sections_required_empty")
        else:
            for section_name in sections_required:
                if str(section_name).strip() not in ALLOWED_SECTION_NAMES:
                    issues.append(f"clinical_line[{line_name}].section_not_allowed:{section_name}")

        applies_when = raw_line.get("applies_when") or []
        for item in applies_when:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").strip()
            if path and path not in ALLOWED_FACT_PATHS:
                issues.append(f"clinical_line[{line_name}].applies_when_path_not_allowed:{path}")

    return issues


def raise_if_invalid(draft: Union[BlueprintDraft, Dict[str, Any]]) -> None:
    issues = validate(draft)
    if issues:
        raise ValueError("; ".join(issues))


__all__ = ["raise_if_invalid", "validate"]
