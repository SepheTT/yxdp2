"""Blueprint intermediate representation (IR) data classes."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ClinicalLineIR:
    """One clinical review line — compiles to one reasoning_unit."""
    name: str
    judge: str
    # applies_when items can be either a natural-language string (matched
    # against a dictionary of known phrases) or a structured dict of the form
    # {path, op, value?, on_high_confidence_fail?, on_low_confidence_fail?,
    # reason_code?}. Mixed lists are allowed during migration.
    applies_when: list = field(default_factory=list)
    pass_when: list[str] = field(default_factory=list)
    needs_plan_when: list[str] = field(default_factory=list)
    issue_when: list[str] = field(default_factory=list)
    ignore: list[str] = field(default_factory=list)
    sections_required: list[str] = field(default_factory=list)
    sections_optional: list[str] = field(default_factory=list)
    facts_required: list[str] = field(default_factory=list)
    facts_optional: list[str] = field(default_factory=list)


@dataclass
class BlueprintIR:
    """Parsed blueprint — ready for compilation."""
    blueprint_version: str
    review_goal: str
    applies_to_include: str
    applies_to_exclude: str
    clinical_lines: list[ClinicalLineIR]


@dataclass
class CompileResult:
    """Output of the blueprint compiler."""
    reasoning_schema: dict
    clinical_intent: str
    logic_notes: str
    warnings: list[str]
    unit_count: int
    checkpoint_count: int
