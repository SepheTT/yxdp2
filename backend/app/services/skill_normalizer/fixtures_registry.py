from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class FixtureMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fixture_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    scenario_kind: Literal["canonical_case", "adversarial_case"]
    category: str = Field(min_length=1)
    status: Literal["placeholder", "ready"]
    compliance_notice: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)


class ExpectedSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_key: str = Field(min_length=1)
    description: str = Field(min_length=1)


class ExpectedFact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact_key: str = Field(min_length=1)
    description: str = Field(min_length=1)


class ExpertBaselineFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_key: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    severity_hint: Optional[str] = None


class Fixture(FixtureMeta):
    model_config = ConfigDict(extra="forbid")

    patient_record_text: str
    expected_sections: list[ExpectedSection]
    expected_facts: list[ExpectedFact]
    expert_baseline_findings: list[ExpertBaselineFinding]
    nl_examples: list[str] = Field(default_factory=list)
    notes: Optional[str] = None


_FIXTURE_ROOT = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "nl_authoring"
_SCHEMA_PATH = _FIXTURE_ROOT / "schema.json"
_FIXTURE_DIR_NAMES = ("canonical_cases", "adversarial_case")
_FIXTURE_META_FIELDS = set(FixtureMeta.model_fields.keys())


def fixture_root() -> Path:
    return _FIXTURE_ROOT


def load_fixture_schema() -> dict[str, Any]:
    with _SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"fixture schema must be an object: {_SCHEMA_PATH}")
    return payload


def _iter_fixture_paths() -> list[Path]:
    paths: list[Path] = []
    for dirname in _FIXTURE_DIR_NAMES:
        case_dir = _FIXTURE_ROOT / dirname
        if case_dir.exists():
            paths.extend(sorted(case_dir.glob("*.json")))
    return paths


def _load_fixture_payload(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"fixture payload must be an object: {path}")
    return payload


def _find_fixture_path(fixture_id: str) -> Optional[Path]:
    normalized = str(fixture_id or "").strip()
    if not normalized:
        return None
    for path in _iter_fixture_paths():
        if path.stem == normalized:
            return path
    return None


def list_available_fixtures() -> list[FixtureMeta]:
    fixtures: list[FixtureMeta] = []
    for path in _iter_fixture_paths():
        fixture = Fixture.model_validate(_load_fixture_payload(path))
        fixtures.append(FixtureMeta.model_validate(fixture.model_dump(include=_FIXTURE_META_FIELDS)))
    return fixtures


def load_fixture(fixture_id: str) -> Fixture:
    path = _find_fixture_path(fixture_id)
    if path is None:
        raise ValueError("fixture_not_found")

    fixture = Fixture.model_validate(_load_fixture_payload(path))
    if not fixture.patient_record_text.strip():
        raise ValueError("fixture_content_not_populated")
    return fixture


__all__ = [
    "Fixture",
    "FixtureMeta",
    "fixture_root",
    "load_fixture",
    "load_fixture_schema",
    "list_available_fixtures",
]
