"""Tests for PR-B1: build_extension_facts node and facts pipeline.

Covers:
  - semantic_roles → section matching
  - Deduplication (same section, multiple roles)
  - document_structure_facts extraction
  - medication_context_facts extraction
  - gastro_facts (PPI direction)
  - neurology_facts (stroke direction)
  - facts_contract validator
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.document_section_service import (  # noqa: E402
    load_section_preset,
    scan_document_sections,
)
from app.services.document_runtime_service import build_document_scan_bundle  # noqa: E402
from app.services.facts_contract_validator import validate_facts_contract  # noqa: E402

_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "document_sections"


def _read_fixture(name: str) -> str:
    return (_FIXTURE_DIR / name).read_text(encoding="utf-8")


def _build_test_document_bundle(fixture_name: str = "sample_multi_section_long.txt") -> dict[str, Any]:
    text = _read_fixture(fixture_name)
    schema = load_section_preset("inpatient_cn_base_v1")
    from app.services.skill_authoring_service import load_facts_contract_preset
    contract = load_facts_contract_preset("chart_qc_inpatient_v1")
    return build_document_scan_bundle(
        parsed_text=text,
        section_schema=schema,
        facts_contract=contract,
        source_file=fixture_name,
    )


class RoleToSectionsMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = _build_test_document_bundle()
        cls.schema = load_section_preset("inpatient_cn_base_v1")










class DocumentStructureFactsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = _build_test_document_bundle()





class BuildExtensionFactsNodeTests(unittest.TestCase):
    def _make_state(self, fixture: str = "sample_multi_section_long.txt") -> dict[str, Any]:
        schema = load_section_preset("inpatient_cn_base_v1")
        from app.services.skill_authoring_service import load_facts_contract_preset
        contract = load_facts_contract_preset("chart_qc_inpatient_v1")
        # Add enabled_extensions to contract
        contract["enabled_extensions"] = [
            "document_structure_facts_v1",
            "medication_context_facts_v1",
            "gastro_facts_v1",
            "neurology_facts_v1",
        ]
        bundle = _build_test_document_bundle(fixture)
        return {
            "skill_authoring_bundle": {
                "chart_qc_case_review": {
                    "section_schema": schema,
                    "facts_contract": contract,
                },
            },
            "document_sections_bundle": {
                "chart_qc_case_review": bundle,
            },
        }








class FactsContractValidatorTests(unittest.TestCase):
    def test_none_contract_produces_warning(self) -> None:
        blockers, warnings = validate_facts_contract(None)
        self.assertEqual(len(blockers), 0)
        self.assertTrue(any(w["code"] == "missing_facts_contract" for w in warnings))

    def test_valid_contract_no_blockers(self) -> None:
        contract = {
            "contract_id": "test",
            "outputs": [
                {
                    "checklist_category": "入院记录",
                    "checklist": {"items": [{"id": "1", "check": "test"}]},
                }
            ],
            "enabled_extensions": ["document_structure_facts_v1"],
            "required_facts": ["scan_summary"],
        }
        blockers, warnings = validate_facts_contract(contract)
        self.assertEqual(len(blockers), 0)

    def test_unknown_extension_produces_warning(self) -> None:
        contract = {
            "enabled_extensions": ["nonexistent_extension_v99"],
        }
        blockers, warnings = validate_facts_contract(contract)
        self.assertTrue(
            any("unknown" in w["code"] for w in warnings),
            f"expected unknown extension warning, got: {warnings}",
        )

    def test_empty_checklist_produces_warning(self) -> None:
        contract = {
            "outputs": [
                {"checklist_category": "test", "checklist": {"items": []}},
            ],
        }
        blockers, warnings = validate_facts_contract(contract)
        self.assertTrue(any("empty_checklist" in w["code"] for w in warnings))


if __name__ == "__main__":
    unittest.main()
