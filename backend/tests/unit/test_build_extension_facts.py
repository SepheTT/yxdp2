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

from app.graph.nodes.build_extension_facts import (  # noqa: E402
    _build_role_to_sections_map,
    _extract_boolean_presence,
    _extract_aggregate_text,
    _find_sections_by_roles,
    _filter_by_keywords,
    _extract_document_structure_facts,
    build_extension_facts,
)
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

    def test_role_map_contains_expected_roles(self) -> None:
        role_map = _build_role_to_sections_map(self.bundle, self.schema)
        for role in ["admission_record", "daily_progress_note", "discharge_summary"]:
            self.assertIn(role, role_map, f"expected role {role} in map")

    def test_deduplication_across_roles(self) -> None:
        """A section with multiple roles should only appear once per find_sections call."""
        role_map = _build_role_to_sections_map(self.bundle, self.schema)
        # 病案首页 has roles: cover_sheet, administrative_summary
        sections = _find_sections_by_roles(
            role_map,
            preferred_roles=["cover_sheet", "administrative_summary"],
            fallback_roles=[],
        )
        indexes = [s["index"] for s in sections]
        self.assertEqual(len(indexes), len(set(indexes)), "sections should be deduplicated by index")

    def test_fallback_roles_used_when_preferred_empty(self) -> None:
        role_map = _build_role_to_sections_map(self.bundle, self.schema)
        sections = _find_sections_by_roles(
            role_map,
            preferred_roles=["nonexistent_role"],
            fallback_roles=["admission_record"],
        )
        self.assertTrue(len(sections) > 0, "should find sections via fallback roles")

    def test_custom_schema_roles_respected(self) -> None:
        """Custom schema with different roles should be read dynamically."""
        custom_schema = {
            "sections": [
                {"section_type": "病案首页", "semantic_roles": ["custom_role_a", "custom_role_b"], "keywords": ["病案首页"]},
            ]
        }
        role_map = _build_role_to_sections_map(self.bundle, custom_schema)
        self.assertIn("custom_role_a", role_map)
        self.assertNotIn("cover_sheet", role_map, "old hardcoded role should not appear")


class KeywordFilterTests(unittest.TestCase):
    def test_filter_matches_keyword(self) -> None:
        sections = [
            {"text": "患者服用奥美拉唑 20mg", "index": 0},
            {"text": "血压正常", "index": 1},
        ]
        filtered = _filter_by_keywords(sections, ["奥美拉唑"])
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["index"], 0)

    def test_filter_with_no_keywords_returns_all(self) -> None:
        sections = [{"text": "任意文本", "index": 0}]
        self.assertEqual(len(_filter_by_keywords(sections, None)), 1)
        self.assertEqual(len(_filter_by_keywords(sections, [])), 1)

    def test_boolean_presence_with_keywords(self) -> None:
        sections = [
            {"text": "NIHSS 评分 3 分，考虑脑梗死", "index": 0},
        ]
        self.assertTrue(_extract_boolean_presence(sections, ["NIHSS", "脑梗"]))
        self.assertFalse(_extract_boolean_presence(sections, ["胃镜"]))


class AggregateTextTests(unittest.TestCase):
    def test_respects_max_chars(self) -> None:
        sections = [
            {"text": "A" * 5000, "index": 0},
            {"text": "B" * 5000, "index": 1},
        ]
        result = _extract_aggregate_text(sections, max_chars=4000)
        self.assertLessEqual(len(result), 4100)  # allow a bit for truncation marker

    def test_keyword_filter_applies(self) -> None:
        sections = [
            {"text": "正常心电图报告", "index": 0},
            {"text": "胃镜检查报告：浅表性胃炎", "index": 1},
        ]
        result = _extract_aggregate_text(sections, keyword_filter=["胃镜"])
        self.assertIn("胃镜", result)
        self.assertNotIn("心电图", result)


class DocumentStructureFactsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = _build_test_document_bundle()

    def test_extracts_section_coverage(self) -> None:
        facts = _extract_document_structure_facts(self.bundle)
        coverage = facts.get("section_coverage") or {}
        self.assertTrue(len(coverage) > 0, "should have section coverage")
        # 入院记录 should be present in sample_a
        self.assertIn("入院记录", coverage)
        self.assertGreater(coverage["入院记录"]["instance_count"], 0)

    def test_reports_missing_sections(self) -> None:
        facts = _extract_document_structure_facts(self.bundle)
        total = facts.get("total_section_count") or 0
        self.assertGreater(total, 0)

    def test_total_count_matches_scan(self) -> None:
        facts = _extract_document_structure_facts(self.bundle)
        scan_summary = self.bundle.get("scan_summary") or {}
        expected = scan_summary.get("summary", {}).get("sections_found") or len(
            scan_summary.get("sections") or []
        )
        self.assertEqual(facts["total_section_count"], expected)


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

    def test_produces_extension_facts_for_all_enabled(self) -> None:
        state = self._make_state()
        result = build_extension_facts(state)
        ext_facts = result.get("extension_facts") or {}
        self.assertIn("chart_qc_case_review", ext_facts)
        review_facts = ext_facts["chart_qc_case_review"]
        self.assertIn("document_structure_facts_v1", review_facts)
        self.assertIn("medication_context_facts_v1", review_facts)
        self.assertIn("gastro_facts_v1", review_facts)
        self.assertIn("neurology_facts_v1", review_facts)

    def test_status_is_ready(self) -> None:
        state = self._make_state()
        result = build_extension_facts(state)
        self.assertEqual(result.get("extension_facts_status"), "ready")

    def test_skipped_when_no_authoring(self) -> None:
        state = {"skill_authoring_bundle": {}, "document_sections_bundle": {}}
        result = build_extension_facts(state)
        self.assertEqual(result.get("extension_facts_status"), "skipped")

    def test_ppi_direction_gastro_facts(self) -> None:
        """Gastro facts should detect PPI-related content."""
        state = self._make_state("sample_multi_section_long.txt")
        result = build_extension_facts(state)
        ext = (result.get("extension_facts") or {}).get("chart_qc_case_review", {})
        gastro = ext.get("gastro_facts_v1", {})
        # gastro_facts should have the expected fields
        self.assertIn("has_endoscopy", gastro)
        self.assertIn("gi_medication_text", gastro)

    def test_neurology_direction(self) -> None:
        """Neurology facts should extract stroke-related content."""
        state = self._make_state("sample_multi_section_long.txt")
        result = build_extension_facts(state)
        ext = (result.get("extension_facts") or {}).get("chart_qc_case_review", {})
        neuro = ext.get("neurology_facts_v1", {})
        self.assertIn("has_stroke_keywords", neuro)
        self.assertIn("neuro_assessment_text", neuro)
        self.assertIn("imaging_neuro_text", neuro)

    def test_document_structure_has_coverage(self) -> None:
        state = self._make_state()
        result = build_extension_facts(state)
        ext = (result.get("extension_facts") or {}).get("chart_qc_case_review", {})
        doc_structure = ext.get("document_structure_facts_v1", {})
        self.assertIn("section_coverage", doc_structure)
        self.assertIn("total_section_count", doc_structure)
        self.assertGreater(doc_structure["total_section_count"], 0)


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
