"""Tests for PR-B5: platform demo skill definitions and authoring bundles.

Verifies:
  - All 3 demo skill JSON files load correctly
  - section_schema, facts_contract, report_template presets resolve
  - enabled_extensions are valid registered extensions
  - compiled_dsl has actionable rules
  - Authoring bundle resolves correctly for each skill
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.document_section_service import load_section_preset  # noqa: E402
from app.services.skill_authoring_service import (  # noqa: E402
    load_facts_contract_preset,
    load_report_template_preset,
    resolve_skill_authoring_bundle,
)

_DEMO_DIR = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "demo_skills"
_FACTS_REGISTRY = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "presets" / "facts" / "registry.json"

DEMO_FILES = [
    "chart_qc_platform_v2.json",
    "neurology_med_risk_v1.json",
    "ppi_analysis_v1.json",
]


def _load_demo(name: str) -> dict[str, Any]:
    with (_DEMO_DIR / name).open("r", encoding="utf-8") as fp:
        return json.load(fp)


def _load_known_extensions() -> set[str]:
    with _FACTS_REGISTRY.open("r", encoding="utf-8") as fp:
        registry = json.load(fp)
    return {ext["extension_id"] for ext in registry.get("extensions", [])}


class DemoSkillDefinitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.known_extensions = _load_known_extensions()

    def test_all_demo_files_load(self) -> None:
        for name in DEMO_FILES:
            with self.subTest(name=name):
                demo = _load_demo(name)
                self.assertIsInstance(demo, dict)
                self.assertTrue(demo.get("skill_code"), f"missing skill_code in {name}")
                self.assertTrue(demo.get("skill_name"), f"missing skill_name in {name}")

    def test_section_schema_presets_resolve(self) -> None:
        for name in DEMO_FILES:
            with self.subTest(name=name):
                demo = _load_demo(name)
                preset_id = demo.get("section_schema_preset")
                if preset_id:
                    schema = load_section_preset(preset_id)
                    self.assertIn("sections", schema)
                    self.assertGreater(len(schema["sections"]), 0)

    def test_facts_contract_presets_resolve(self) -> None:
        for name in DEMO_FILES:
            with self.subTest(name=name):
                demo = _load_demo(name)
                preset_id = demo.get("facts_contract_preset")
                if preset_id:
                    contract = load_facts_contract_preset(preset_id)
                    self.assertIn("contract_id", contract)

    def test_report_template_presets_resolve(self) -> None:
        for name in DEMO_FILES:
            with self.subTest(name=name):
                demo = _load_demo(name)
                preset_id = demo.get("report_template_preset")
                if preset_id:
                    template = load_report_template_preset(preset_id)
                    self.assertIn("template_id", template)

    def test_enabled_extensions_are_valid(self) -> None:
        for name in DEMO_FILES:
            with self.subTest(name=name):
                demo = _load_demo(name)
                for ext_id in demo.get("enabled_extensions", []):
                    self.assertIn(
                        ext_id,
                        self.known_extensions,
                        f"unknown extension {ext_id} in {name}",
                    )

    def test_compiled_dsl_has_rules(self) -> None:
        for name in DEMO_FILES:
            with self.subTest(name=name):
                demo = _load_demo(name)
                dsl = demo.get("compiled_dsl", {})
                rules = dsl.get("rules", [])
                self.assertGreater(len(rules), 0, f"no rules in {name}")
                for rule in rules:
                    self.assertTrue(rule.get("rule_id"), f"rule missing rule_id in {name}")
                    self.assertTrue(rule.get("checkpoint"), f"rule missing checkpoint in {name}")

    def test_authoring_bundle_resolves(self) -> None:
        for name in DEMO_FILES:
            with self.subTest(name=name):
                demo = _load_demo(name)
                section_schema = None
                facts_contract = None
                report_template = None
                if demo.get("section_schema_preset"):
                    section_schema = load_section_preset(demo["section_schema_preset"])
                if demo.get("facts_contract_preset"):
                    facts_contract = load_facts_contract_preset(demo["facts_contract_preset"])
                if demo.get("report_template_preset"):
                    report_template = load_report_template_preset(demo["report_template_preset"])

                bundle = resolve_skill_authoring_bundle(
                    review_type=demo.get("applicable_review_type", ""),
                    capability_type=demo.get("capability_type"),
                    section_schema=section_schema,
                    facts_contract=facts_contract,
                    report_template=report_template,
                    authoring_meta=demo.get("authoring_meta"),
                    fill_missing=False,
                )
                self.assertIsNotNone(bundle.get("section_schema"), f"section_schema missing in {name}")
                self.assertIsNotNone(bundle.get("facts_contract"), f"facts_contract missing in {name}")
                self.assertIsNotNone(bundle.get("report_template"), f"report_template missing in {name}")


class DemoSkillComparisonTests(unittest.TestCase):
    """Verify platform demo skills can produce extension facts."""

    def test_chart_qc_v2_uses_document_structure_extension(self) -> None:
        demo = _load_demo("chart_qc_platform_v2.json")
        self.assertIn("document_structure_facts_v1", demo["enabled_extensions"])
        self.assertIn("medication_context_facts_v1", demo["enabled_extensions"])

    def test_neurology_skill_uses_neurology_extension(self) -> None:
        demo = _load_demo("neurology_med_risk_v1.json")
        self.assertIn("neurology_facts_v1", demo["enabled_extensions"])
        self.assertIn("medication_context_facts_v1", demo["enabled_extensions"])

    def test_ppi_skill_uses_gastro_extension(self) -> None:
        demo = _load_demo("ppi_analysis_v1.json")
        self.assertIn("gastro_facts_v1", demo["enabled_extensions"])
        self.assertIn("medication_context_facts_v1", demo["enabled_extensions"])

    def test_chart_qc_v2_has_comparison_target(self) -> None:
        demo = _load_demo("chart_qc_platform_v2.json")
        meta = demo.get("authoring_meta", {})
        self.assertEqual(meta.get("comparison_target"), "bingli-zhikong-new")

    def test_all_skills_are_medical_strict(self) -> None:
        for name in DEMO_FILES:
            with self.subTest(name=name):
                demo = _load_demo(name)
                self.assertEqual(demo.get("execution_profile"), "medical_strict")

    def test_all_skills_are_case_scope(self) -> None:
        for name in DEMO_FILES:
            with self.subTest(name=name):
                demo = _load_demo(name)
                self.assertEqual(demo.get("skill_scope"), "case")


if __name__ == "__main__":
    unittest.main()
