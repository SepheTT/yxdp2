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

    def test_build_and_extract_clinical_event_bundle(self) -> None:
        from app.services.clinical_method_bundle_service import (
            CLINICAL_EVENT_RUNTIME_ADAPTER,
            build_clinical_method_bundle,
            extract_clinical_method_components,
        )

        bundle = build_clinical_method_bundle(
            review_type="clinical_event_review",
            capability_type="clinical_event",
            clinical_intent="当化验异常时触发点评",
            logic_notes="重点关注高风险异常值",
            authoring_meta={"compat_mode": "legacy_clinical_event_adapter"},
            reasoning_schema={"reasoning_units": [{"unit_id": "event-unit", "unit_type": "review", "checkpoints": []}]},
            explicit_fields={"authoring_meta"},
            source="clinical_event_studio_update",
            runtime_adapter=CLINICAL_EVENT_RUNTIME_ADAPTER,
            input_schema={"fields": [{"key": "event_type", "required": True}]},
            event_trigger={"trigger_type": "lab_result", "dispatch_mode": "manual"},
        )

        self.assertEqual(bundle["runtime_adapter"], CLINICAL_EVENT_RUNTIME_ADAPTER)
        self.assertEqual(bundle["bundle_version"], "clinical_event_v1")
        self.assertEqual(bundle["clinical_mode"], "clinical_event")
        self.assertEqual(bundle["input_schema"]["fields"][0]["key"], "event_type")
        self.assertEqual(bundle["event_trigger"]["trigger_type"], "lab_result")

        extracted = extract_clinical_method_components(
            bundle,
            review_type="clinical_event_review",
            capability_type="clinical_event",
        )
        assert extracted is not None
        self.assertEqual(extracted["runtime_adapter"], CLINICAL_EVENT_RUNTIME_ADAPTER)
        self.assertEqual(extracted["clinical_mode"], "clinical_event")
        self.assertEqual(extracted["input_schema"]["fields"][0]["key"], "event_type")
        self.assertEqual(extracted["event_trigger"]["trigger_type"], "lab_result")

    def test_runtime_context_legacy_event_fields_fallback(self) -> None:
        from app.services.clinical_method_bundle_service import (
            CLINICAL_EVENT_RUNTIME_ADAPTER,
            resolve_clinical_runtime_context,
        )

        resolved = resolve_clinical_runtime_context(
            review_type="clinical_event_review",
            capability_type="clinical_event",
            clinical_intent="legacy event intent",
            logic_notes="legacy event notes",
            runtime_adapter=CLINICAL_EVENT_RUNTIME_ADAPTER,
            input_schema={"fields": [{"key": "event_summary", "required": True}]},
            event_trigger={"trigger_type": "manual_event"},
        )

        self.assertEqual(resolved["runtime_adapter"], CLINICAL_EVENT_RUNTIME_ADAPTER)
        self.assertEqual(resolved["clinical_mode"], "clinical_event")
        self.assertEqual(resolved["clinical_intent"], "legacy event intent")
        self.assertEqual(resolved["input_schema"]["fields"][0]["key"], "event_summary")
        self.assertEqual(resolved["event_trigger"]["trigger_type"], "manual_event")

    def test_extract_components_supports_flat_runtime_bundle_structure(self) -> None:
        from app.services.clinical_method_bundle_service import extract_clinical_method_components

        extracted = extract_clinical_method_components(
            {
                "bundle_type": "clinical_method_bundle",
                "bundle_version": "clinical_case_v1",
                "runtime_adapter": "clinical_case",
                "review_type": "chart_qc_case_review",
                "capability_type": "chart_qc",
                "clinical_intent": "flat intent",
                "logic_notes": "flat notes",
                "section_schema": {"schema_id": "flat-schema", "sections": [{"section_type": "入院记录"}]},
                "facts_contract": {"contract_id": "flat-contract"},
                "report_template": {"template_id": "flat-template"},
                "authoring_meta": {"compat_mode": "legacy_chart_qc_adapter"},
            },
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
        )

        assert extracted is not None
        self.assertEqual(extracted["clinical_intent"], "flat intent")
        self.assertEqual(extracted["authoring_bundle"]["section_schema"]["schema_id"], "flat-schema")
        self.assertEqual(extracted["authoring_bundle"]["facts_contract"]["contract_id"], "flat-contract")

    def test_build_event_bundle_marks_legacy_adapter_for_legacy_source(self) -> None:
        from app.services.clinical_method_bundle_service import (
            CLINICAL_EVENT_RUNTIME_ADAPTER,
            build_clinical_method_bundle,
        )

        bundle = build_clinical_method_bundle(
            review_type="clinical_event_review",
            capability_type="clinical_event",
            clinical_intent="legacy event",
            logic_notes="legacy event notes",
            authoring_meta={},
            explicit_fields={"authoring_meta"},
            source="legacy_event_import",
            runtime_adapter=CLINICAL_EVENT_RUNTIME_ADAPTER,
        )

        self.assertEqual(bundle["compatibility"]["adapter"], "legacy_clinical_event_adapter")

    def test_resolve_runtime_context_handles_null_authoring_bundle(self) -> None:
        from app.services.clinical_method_bundle_service import resolve_clinical_runtime_context

        resolved = resolve_clinical_runtime_context(
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
            authoring_bundle=None,
            section_schema={"schema_id": "legacy-schema", "sections": [{"section_type": "病程记录"}]},
            facts_contract={"contract_id": "legacy-contract"},
            report_template={"template_id": "legacy-template"},
            clinical_intent="legacy only",
            logic_notes="legacy notes",
        )

        self.assertEqual(resolved["source"], "legacy_fields")
        self.assertEqual(resolved["authoring_bundle"]["section_schema"]["schema_id"], "legacy-schema")
        self.assertEqual(resolved["authoring_bundle"]["facts_contract"]["contract_id"], "legacy-contract")


if __name__ == "__main__":
    unittest.main()
