"""D2 extraction micro-pack: regression tests for stroke_type classification.

Tests _build_clinical_typing() against stored variant data under
storage/regression-packs/{SKILL_ID}/extraction/.
Each variant has input_text.txt (diagnosis snippet) and expected.json
with fact_level_checks specifying expected stroke_type and must_not_be.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from app.graph.nodes.extract_clinical_facts_v1 import _build_clinical_typing

SKILL_ID = "d84fdbc3-f37b-40a2-8a30-735b718497aa"
PACK_DIR = Path(__file__).resolve().parents[2] / "storage" / "regression-packs" / SKILL_ID / "extraction"


def _minimal_patient_facts(diagnoses: list[str] | str) -> dict:
    """Build minimal patient_facts with only the diagnosis text."""
    if isinstance(diagnoses, str):
        diagnoses = [diagnoses]
    return {
        "diagnoses": diagnoses,
        "comorbidities": [],
        "medications": [],
        "discharge_medications": [],
        "lab_results": [],
        "vitals": [],
        "procedures": [],
        "course_events": [],
        "adverse_events": [],
        "medication_timeline": [],
        "medication_changes": [],
        "clinical_flags": {},
        "document_profile": {},
    }


def _resolve_path(obj: dict, path: str):
    """Resolve dotted path like 'clinical_typing.stroke_type'."""
    parts = path.split(".")
    current = obj
    for part in parts:
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _run_variant(variant_name: str) -> None:
    """Run a single extraction variant and assert expectations."""
    variant_dir = PACK_DIR / variant_name
    input_text = (variant_dir / "input_text.txt").read_text(encoding="utf-8").strip()
    expected_data = json.loads((variant_dir / "expected.json").read_text(encoding="utf-8"))

    # Split multi-line input into separate diagnoses entries so that
    # _contains_any_positive sees each line independently.
    diagnosis_lines = [line.strip() for line in input_text.splitlines() if line.strip()]
    patient_facts = _minimal_patient_facts(diagnosis_lines)
    raw_typing = _build_clinical_typing(patient_facts)
    # Wrap in clinical_typing key to match the full clinical_decision_facts structure
    clinical_facts = {"clinical_typing": raw_typing}

    for check in expected_data["fact_level_checks"]:
        actual = _resolve_path(clinical_facts, check["path"])
        expected = check["expected"]
        must_not_be = check.get("must_not_be", [])

        assert actual == expected, (
            f"[{variant_name}] {check['path']}: expected={expected}, actual={actual}"
        )
        assert actual not in must_not_be, (
            f"[{variant_name}] {check['path']}: actual={actual} is in must_not_be={must_not_be}"
        )


class TestExtractionRegression(unittest.TestCase):
    """D2 extraction micro-pack regression tests."""

    def test_exclude_hemorrhage(self):
        _run_variant("variant_01_exclude_hemorrhage")

    def test_positive_hemorrhage(self):
        _run_variant("variant_02_positive_hemorrhage")

    def test_ambiguous_tia(self):
        _run_variant("variant_03_ambiguous_tia")

    def test_exclude_variant_wording(self):
        _run_variant("variant_04_exclude_variant_wording")


if __name__ == "__main__":
    unittest.main()
