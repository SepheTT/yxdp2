from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_authoring_service import (  # noqa: E402
    load_facts_contract_preset,
    load_report_template_preset,
    resolve_skill_authoring_bundle,
)


_REPO_ROOT = Path(__file__).resolve().parents[3]
_LEGACY_SCAN_PATH = _REPO_ROOT / "storage/skill-templates/bingli-zhikong-new/scripts/scan_structure.py"


def _load_legacy_scan_module():
    spec = importlib.util.spec_from_file_location("legacy_scan_structure", _LEGACY_SCAN_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class SkillAuthoringServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.legacy = _load_legacy_scan_module()
        cls.legacy_checklists = cls.legacy.load_checklists(str(_LEGACY_SCAN_PATH.parent / "checklists"))

    def test_load_facts_contract_preset_matches_legacy_checklists(self) -> None:
        contract = load_facts_contract_preset("chart_qc_inpatient_v1")

        self.assertEqual(contract["contract_id"], "chart_qc_inpatient_v1")
        self.assertEqual(contract["source_schema_id"], "inpatient_cn_base_v1")
        self.assertEqual(len(contract["outputs"]), len(self.legacy_checklists))
        self.assertEqual(contract["required_facts"][0], "scan_summary")

        outputs_by_category = {
            item["checklist_category"]: item["checklist"]
            for item in contract["outputs"]
        }
        for category, legacy_checklist in self.legacy_checklists.items():
            self.assertIn(category, outputs_by_category)
            self.assertEqual(
                [item["id"] for item in outputs_by_category[category]["items"]],
                [item["id"] for item in legacy_checklist["items"]],
            )

    def test_load_report_template_preset_matches_legacy_section_order(self) -> None:
        template = load_report_template_preset("chart_qc_inpatient_v1")

        self.assertEqual(template["template_id"], "chart_qc_inpatient_v1")
        self.assertEqual(template["output_path"], "/output/report.md")
        self.assertEqual(
            [item["key"] for item in template["sections"]],
            [
                "overview",
                "missing_required_documents",
                "finding_details",
                "completeness_warnings",
                "detected_documents",
            ],
        )
        self.assertIn("严重缺陷", template["severity_order"])

    def test_resolve_skill_authoring_bundle_fills_chart_qc_defaults(self) -> None:
        bundle = resolve_skill_authoring_bundle(
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
            fill_missing=True,
        )

        self.assertEqual(bundle["section_schema"]["schema_id"], "inpatient_cn_base_v1")
        self.assertEqual(bundle["facts_contract"]["contract_id"], "chart_qc_inpatient_v1")
        self.assertEqual(bundle["report_template"]["template_id"], "chart_qc_inpatient_v1")
        self.assertEqual(bundle["resolved_sources"]["section_schema"], "preset")
        self.assertEqual(bundle["authoring_meta"]["compat_mode"], "legacy_chart_qc_defaults")

    def test_resolve_skill_authoring_bundle_fills_medication_analysis_defaults(self) -> None:
        bundle = resolve_skill_authoring_bundle(
            review_type="medication_analysis_case_review",
            capability_type="medication_analysis",
            fill_missing=True,
        )

        self.assertEqual(bundle["section_schema"]["schema_id"], "inpatient_cn_base_v1")
        self.assertEqual(bundle["facts_contract"]["contract_id"], "generic_clinical_facts_contract_v1")
        self.assertEqual(bundle["facts_contract"]["outputs"], [])
        self.assertEqual(bundle["facts_contract"]["section_result_contract"]["mode"], "generic_case_sections")
        self.assertIn("clinical_facts.clinical_typing", bundle["facts_contract"]["required_facts"])
        self.assertIn("patient_facts.lab_results", bundle["facts_contract"]["required_facts"])
        self.assertEqual(bundle["report_template"]["template_id"], "medication_analysis_case_review_v1")
        self.assertEqual(
            bundle["authoring_meta"]["preset_refs"]["facts_contract_id"],
            "generic_clinical_facts_contract_v1",
        )

    def test_resolve_skill_authoring_bundle_fills_followup_plan_defaults(self) -> None:
        bundle = resolve_skill_authoring_bundle(
            review_type="followup_plan",
            capability_type="clinical_method",
            fill_missing=True,
        )

        self.assertEqual(bundle["section_schema"]["schema_id"], "inpatient_cn_base_v1")
        self.assertEqual(bundle["facts_contract"]["contract_id"], "generic_clinical_facts_contract_v1")
        self.assertEqual(bundle["facts_contract"]["outputs"], [])
        self.assertEqual(bundle["report_template"]["template_id"], "followup_plan_v1")
        self.assertEqual(
            bundle["authoring_meta"]["preset_refs"]["facts_contract_id"],
            "generic_clinical_facts_contract_v1",
        )

    def test_explicit_empty_authoring_fields_are_not_overwritten(self) -> None:
        bundle = resolve_skill_authoring_bundle(
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
            section_schema={},
            facts_contract={},
            report_template={},
            authoring_meta={},
            fill_missing=True,
            explicit_fields={"section_schema", "facts_contract", "report_template", "authoring_meta"},
        )

        self.assertEqual(bundle["section_schema"], {})
        self.assertEqual(bundle["facts_contract"], {})
        self.assertEqual(bundle["report_template"], {})
        self.assertEqual(bundle["authoring_meta"], {})
