"""YAML blueprint parser → BlueprintIR."""
from __future__ import annotations

import yaml

from .schema import BlueprintIR, ClinicalLineIR


class BlueprintParseError(Exception):
    """Raised when blueprint YAML is malformed or missing required fields."""


def _as_list(val) -> list[str]:
    """Coerce a value to list[str], handling None / str / list."""
    if val is None:
        return []
    if isinstance(val, str):
        return [val]
    if isinstance(val, list):
        return [str(v) for v in val]
    return [str(val)]


def _as_applies_when(val) -> list:
    """applies_when is special: list items may be strings (legacy NL) or
    dicts (structured form). Keep dicts intact; everything else falls through
    to str so the compiler can still route it through the NL dictionary.
    """
    if val is None:
        return []
    if isinstance(val, dict):
        return [val]
    if isinstance(val, str):
        return [val]
    if isinstance(val, list):
        return [v if isinstance(v, dict) else str(v) for v in val]
    return [str(val)]


def _parse_sections(raw: dict | None) -> tuple[list[str], list[str]]:
    """Parse '需要看的病历部分' block → (required, optional)."""
    if not raw or not isinstance(raw, dict):
        return [], []
    required = _as_list(raw.get("必看"))
    optional = _as_list(raw.get("参考"))
    return required, optional


def _parse_facts(raw: dict | None) -> tuple[list[str], list[str]]:
    """Parse '需要看的结构化事实' block → (required, optional)."""
    if not raw or not isinstance(raw, dict):
        return [], []
    required = _as_list(raw.get("必看"))
    optional = _as_list(raw.get("参考"))
    return required, optional


def _parse_clinical_line(raw: dict) -> ClinicalLineIR:
    """Parse a single clinical_line dict into ClinicalLineIR."""
    if not isinstance(raw, dict):
        raise BlueprintParseError(
            f"clinical_lines entry must be a mapping, got {type(raw).__name__}: {raw!r}"
        )
    name = str(raw.get("name", "")).strip()
    judge = str(raw.get("judge", "")).strip()
    if not name:
        raise BlueprintParseError("clinical_line is missing 'name'")
    if not judge:
        raise BlueprintParseError(f"clinical_line '{name}' is missing 'judge'")

    sections_req, sections_opt = _parse_sections(raw.get("需要看的病历部分"))
    facts_req, facts_opt = _parse_facts(raw.get("需要看的结构化事实"))

    return ClinicalLineIR(
        name=name,
        judge=judge,
        applies_when=_as_applies_when(raw.get("applies_when")),
        pass_when=_as_list(raw.get("pass_when")),
        needs_plan_when=_as_list(raw.get("needs_plan_when")),
        issue_when=_as_list(raw.get("issue_when")),
        ignore=_as_list(raw.get("ignore")),
        sections_required=sections_req,
        sections_optional=sections_opt,
        facts_required=facts_req,
        facts_optional=facts_opt,
    )


def parse_blueprint(yaml_text: str) -> BlueprintIR:
    """Parse blueprint YAML text into a BlueprintIR.

    Raises BlueprintParseError on invalid input.
    """
    try:
        data = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        raise BlueprintParseError(f"Invalid YAML: {exc}") from exc

    if not isinstance(data, dict):
        raise BlueprintParseError("Blueprint must be a YAML mapping")

    review_goal = str(data.get("review_goal", "")).strip()
    if not review_goal:
        raise BlueprintParseError("Blueprint is missing 'review_goal'")

    applies_to = data.get("applies_to") or {}
    if isinstance(applies_to, str):
        applies_to = {"病种": applies_to}

    raw_lines = data.get("clinical_lines")
    if not raw_lines or not isinstance(raw_lines, list):
        raise BlueprintParseError("Blueprint must have at least one 'clinical_lines' entry")

    clinical_lines = [_parse_clinical_line(line) for line in raw_lines]

    return BlueprintIR(
        blueprint_version=str(data.get("blueprint_version", "1.0")),
        review_goal=review_goal,
        applies_to_include=str(applies_to.get("病种", "")),
        applies_to_exclude=str(applies_to.get("排除", "")),
        clinical_lines=clinical_lines,
    )
