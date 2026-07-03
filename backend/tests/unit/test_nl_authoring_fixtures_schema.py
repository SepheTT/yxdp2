from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.fixtures_registry import (
    Fixture,
    list_available_fixtures,
    load_fixture,
    load_fixture_schema,
)


_FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "nl_authoring"
_EXPECTED_FIXTURE_IDS = {
    "dirty_ocr_missing_sections",
    "elderly_polypharmacy",
    "generic_chart_qc_complete",
    "medication_timeline_conflict",
    "noisy_ocr_fragmented_chart",
    "oncology_inpatient",
    "stroke_secondary_prevention",
    "typical_inpatient",
}
_READY_FIXTURE_IDS = {
    "elderly_polypharmacy",
    "generic_chart_qc_complete",
    "medication_timeline_conflict",
    "noisy_ocr_fragmented_chart",
    "oncology_inpatient",
    "stroke_secondary_prevention",
    "typical_inpatient",
}
_PLACEHOLDER_FIXTURE_IDS = {
    "dirty_ocr_missing_sections",
}


class TestNLAuthoringFixturesSchema(unittest.TestCase):
    def test_schema_json_matches_runtime_fixture_model(self) -> None:
        self.maxDiff = None
        self.assertEqual(load_fixture_schema(), Fixture.model_json_schema())

    def test_all_fixture_files_validate_and_match_expected_readiness(self) -> None:
        fixture_paths = sorted(
            list((_FIXTURE_ROOT / "canonical_cases").glob("*.json"))
            + list((_FIXTURE_ROOT / "adversarial_case").glob("*.json"))
        )
        self.assertEqual(len(fixture_paths), len(_EXPECTED_FIXTURE_IDS))

        for path in fixture_paths:
            with path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
            fixture = Fixture.model_validate(payload)
            if fixture.fixture_id in _READY_FIXTURE_IDS:
                self.assertEqual(fixture.status, "ready")
                self.assertTrue(fixture.patient_record_text.strip())
            else:
                self.assertIn(fixture.fixture_id, _PLACEHOLDER_FIXTURE_IDS)
                self.assertEqual(fixture.status, "placeholder")
                self.assertEqual(fixture.patient_record_text, "")
            self.assertTrue(fixture.expected_sections)
            self.assertTrue(fixture.expected_facts)
            self.assertTrue(fixture.expert_baseline_findings)

    def test_list_available_fixtures_returns_expected_ready_and_placeholder_meta(self) -> None:
        fixtures = list_available_fixtures()
        self.assertEqual(len(fixtures), len(_EXPECTED_FIXTURE_IDS))
        self.assertEqual({item.fixture_id for item in fixtures}, _EXPECTED_FIXTURE_IDS)
        ready_ids = {item.fixture_id for item in fixtures if item.status == "ready"}
        placeholder_ids = {item.fixture_id for item in fixtures if item.status == "placeholder"}
        self.assertEqual(ready_ids, _READY_FIXTURE_IDS)
        self.assertEqual(placeholder_ids, _PLACEHOLDER_FIXTURE_IDS)

    def test_load_fixture_returns_ready_fixture_payload(self) -> None:
        fixture = load_fixture("typical_inpatient")
        self.assertEqual(fixture.status, "ready")
        self.assertTrue(fixture.patient_record_text.strip())
        self.assertGreaterEqual(len(fixture.expected_sections), 2)

    def test_load_fixture_returns_ready_adversarial_fixture_payload(self) -> None:
        fixture = load_fixture("noisy_ocr_fragmented_chart")
        self.assertEqual(fixture.status, "ready")
        self.assertTrue(fixture.patient_record_text.strip())
        self.assertEqual(fixture.scenario_kind, "adversarial_case")

    def test_load_fixture_returns_stroke_phase8_golden_payload(self) -> None:
        fixture = load_fixture("stroke_secondary_prevention")
        self.assertEqual(fixture.status, "ready")
        self.assertEqual(fixture.scenario_kind, "canonical_case")
        self.assertEqual(fixture.category, "stroke_secondary_prevention")
        self.assertIn("stroke", fixture.tags)
        self.assertIn("Phase 8", fixture.notes or "")
        self.assertTrue(any("antiplatelet" in item.fact_key for item in fixture.expected_facts))
        self.assertTrue(any("脑卒中用药点评" in item for item in fixture.nl_examples))

    def test_load_fixture_rejects_unpopulated_placeholder(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            load_fixture("dirty_ocr_missing_sections")
        self.assertEqual(str(ctx.exception), "fixture_content_not_populated")


if __name__ == "__main__":
    unittest.main()
