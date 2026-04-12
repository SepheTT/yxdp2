from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class ClinicalMethodBundleServiceTests(unittest.TestCase):
    def test_build_and_extract_clinical_method_bundle(self) -> None:
        from app.services.clinical_method_bundle_service import (
            build_clinical_method_bundle,
            extract_clinical_method_components,
        )

        bundle = build_clinical_method_bundle(
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
            clinical_intent="针对住院病历进行结构化质控",
            logic_notes="优先核查关键病程与出院记录",
            section_schema={
                "schema_id": "bundle-schema",
                "sections": [
                    {
                        "section_type": "入院记录",
                        "keywords": ["入院记录"],
                        "semantic_roles": ["admission_record"],
                    }
                ],
            },
            facts_contract={"contract_id": "bundle-contract", "required_facts": ["diagnoses"]},
            report_template={"template_id": "bundle-template", "sections": [{"key": "summary"}]},
            authoring_meta={"compat_mode": "legacy_chart_qc_adapter"},
            reasoning_schema={"reasoning_units": [{"unit_id": "u-1", "unit_type": "review", "checkpoints": []}]},
            explicit_fields={"section_schema", "facts_contract", "report_template", "authoring_meta"},
            source="legacy_chart_studio_update",
        )

        self.assertEqual(bundle["bundle_type"], "clinical_method_bundle")
        self.assertEqual(bundle["runtime_adapter"], "clinical_case")
        self.assertEqual(bundle["authoring_bundle"]["section_schema"]["schema_id"], "bundle-schema")
        self.assertEqual(bundle["reasoning_schema"]["reasoning_units"][0]["unit_id"], "u-1")

        extracted = extract_clinical_method_components(
            bundle,
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
        )
        assert extracted is not None
        self.assertEqual(extracted["clinical_intent"], "针对住院病历进行结构化质控")
        self.assertEqual(extracted["logic_notes"], "优先核查关键病程与出院记录")
        self.assertEqual(extracted["authoring_bundle"]["facts_contract"]["contract_id"], "bundle-contract")
        self.assertEqual(extracted["source"], "runtime_bundle")

    def test_runtime_context_prefers_runtime_bundle_over_legacy_fields(self) -> None:
        from app.services.clinical_method_bundle_service import (
            build_clinical_method_bundle,
            resolve_clinical_runtime_context,
        )

        runtime_bundle = build_clinical_method_bundle(
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
            clinical_intent="bundle intent",
            logic_notes="bundle notes",
            section_schema={
                "schema_id": "bundle-schema",
                "sections": [
                    {
                        "section_type": "入院记录",
                        "keywords": ["入院记录"],
                        "semantic_roles": ["admission_record"],
                    }
                ],
            },
            facts_contract={"contract_id": "bundle-contract", "required_facts": ["diagnoses"]},
            report_template={"template_id": "bundle-template", "sections": [{"key": "summary"}]},
            authoring_meta={"compat_mode": "legacy_chart_qc_adapter"},
            reasoning_schema={"reasoning_units": [{"unit_id": "bundle-unit", "unit_type": "review", "checkpoints": []}]},
            explicit_fields={"section_schema", "facts_contract", "report_template", "authoring_meta"},
        )

        resolved = resolve_clinical_runtime_context(
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
            runtime_bundle=runtime_bundle,
            section_schema={"schema_id": "legacy-schema", "sections": []},
            facts_contract={"contract_id": "legacy-contract"},
            report_template={"template_id": "legacy-template"},
            reasoning_schema={"reasoning_units": [{"unit_id": "legacy-unit"}]},
            clinical_intent="legacy intent",
            logic_notes="legacy notes",
        )

        self.assertEqual(resolved["source"], "runtime_bundle")
        self.assertEqual(resolved["clinical_intent"], "bundle intent")
        self.assertEqual(resolved["logic_notes"], "bundle notes")
        self.assertEqual(resolved["authoring_bundle"]["section_schema"]["schema_id"], "bundle-schema")
        self.assertEqual(resolved["reasoning_schema"]["reasoning_units"][0]["unit_id"], "bundle-unit")


if __name__ == "__main__":
    unittest.main()
