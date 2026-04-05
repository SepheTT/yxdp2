from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.document_runtime_service import build_document_scan_bundle  # noqa: E402
from app.services.document_section_service import load_section_preset  # noqa: E402
from app.services.skill_authoring_service import load_facts_contract_preset  # noqa: E402


_FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "chart_qc_field_eval"


class DocumentFieldHintServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.section_schema = load_section_preset("inpatient_cn_base_v1")
        cls.facts_contract = load_facts_contract_preset("chart_qc_inpatient_v1")

    def _build_scan_bundle(self, filename: str) -> dict:
        parsed_text = (_FIXTURE_ROOT / filename).read_text(encoding="utf-8")
        return build_document_scan_bundle(
            parsed_text=parsed_text,
            section_schema=self.section_schema,
            facts_contract=self.facts_contract,
            source_file=filename,
        )

    def test_field_hint_summary_detects_homepage_a_failures(self) -> None:
        scan_bundle = self._build_scan_bundle("field_homepage_a.txt")

        field_summary = scan_bundle.get("field_check_summary") or {}
        self.assertEqual(
            sorted(field_summary.get("suggested_fail_item_ids") or []),
            ["CF-11", "CF-40", "CF-50", "CF-51"],
        )
        section_file = (scan_bundle.get("section_files") or [])[0]
        hint_map = {
            str(item.get("item_id") or ""): item
            for item in (section_file.get("field_hints") or [])
            if isinstance(item, dict)
        }
        self.assertEqual(hint_map["CF-11"]["reason"], "empty_value")
        self.assertEqual(hint_map["CF-40"]["reason"], "invalid_placeholder")
        self.assertEqual(hint_map["CF-50"]["reason"], "all_care_days_empty")
        self.assertEqual(hint_map["CF-51"]["reason"], "rescue_counts_empty")

    def test_field_hint_summary_detects_homepage_b_failures(self) -> None:
        scan_bundle = self._build_scan_bundle("field_homepage_b.txt")

        field_summary = scan_bundle.get("field_check_summary") or {}
        self.assertEqual(
            sorted(field_summary.get("suggested_fail_item_ids") or []),
            ["CF-35", "CF-39", "CF-40"],
        )
        section_file = (scan_bundle.get("section_files") or [])[0]
        hint_map = {
            str(item.get("item_id") or ""): item
            for item in (section_file.get("field_hints") or [])
            if isinstance(item, dict)
        }
        self.assertEqual(hint_map["CF-35"]["reason"], "empty_value")
        self.assertEqual(hint_map["CF-39"]["reason"], "empty_value")
        self.assertEqual(hint_map["CF-40"]["reason"], "invalid_placeholder")


if __name__ == "__main__":
    unittest.main()
