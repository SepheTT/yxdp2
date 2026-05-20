from __future__ import annotations

import json
from pathlib import Path
import unittest
from unittest.mock import patch

from app.blueprint.validator import validate_compiled_schema


PACKAGE_ROOT = (
    Path(__file__).resolve().parents[2]
    / "app"
    / "chart_platform"
    / "method_packages"
    / "medication_order_safety_v0"
)


def _package_json(path: str) -> dict:
    return json.loads((PACKAGE_ROOT / path).read_text(encoding="utf-8"))


def _package_text(path: str) -> str:
    return (PACKAGE_ROOT / path).read_text(encoding="utf-8")


def _package_version_row() -> dict:
    return {
        "skill_id": "skill-medication-order-safety-v0",
        "skill_code": "medication_order_safety_v0",
        "skill_version_id": "sv-medication-order-safety-v0",
        "version_label": "v0.1.0",
        "compiled_dsl_json": _package_text("compiled/compiled_dsl.json"),
        "validation_result": "pass",
        "bound_doc_count": 1,
        "execution_profile": "medical_strict",
        "skill_scope": "case",
        "capability_type": "medication_analysis",
        "runtime_bundle_json": _package_text("compiled/runtime_bundle.json"),
        "authoring_bundle_json": _package_text("compiled/authoring_bundle.json"),
        "section_schema_json": None,
        "facts_contract_json": _package_text("source/facts_contract.json"),
        "report_template_json": _package_text("source/report_template.json"),
        "authoring_meta_json": _package_text("source/authoring_meta.json"),
        "reasoning_schema_json": _package_text("source/reasoning_schema.json"),
        "skill_config_json": _package_text("source/skill_config.json"),
        "output_object_types_json": "[]",
        "clinical_intent": "fallback clinical intent",
        "logic_notes": "",
        "method_compile_hash": "sha256:test",
        "facts_contract_id": "pharmacy_l1_core_v0_contract",
        "catalog_id": None,
        "catalog_version": None,
        "catalog_hash": None,
        "report_template_id": "medication_order_safety_case_report_v0",
    }


def _runtime_state(patient_facts: dict | None = None) -> dict:
    schema = _package_json("source/reasoning_schema.json")
    return {
        "run_id": "run-medication-order-safety-v0",
        "review_types": ["medication_order_safety_review"],
        "facts_contract_id": "pharmacy_l1_core_v0_contract",
        "current_capability_type": "medication_analysis",
        "skill_meta_bundle": {
            "medication_order_safety_review": {
                "reasoning_mode": "platform_prompt",
                "reasoning_schema": schema,
                "clinical_intent": "用药医嘱安全检查",
                "logic_notes": "Pilot; empty source_refs fail closed.",
            }
        },
        "skill_authoring_bundle": {"medication_order_safety_review": {"section_schema": {"sections": []}}},
        "document_sections_bundle": {"medication_order_safety_review": {"section_files": []}},
        "patient_facts": patient_facts
        or {
            "pharmacy_core": {
                "patient_basics": {"age_years": None, "sex": "unknown", "weight_kg": None},
                "medication_orders": [
                    {
                        "raw_name": "头孢曲松",
                        "dose_text": "",
                        "frequency": "",
                        "route": "",
                        "source_refs": [],
                    }
                ],
                "key_labs": [],
                "missingness": [
                    {
                        "key": "missing_medication_order_core_fields",
                        "status": "unknown",
                        "related_path": "patient_facts.pharmacy_core.medication_orders.med_0",
                        "detail": "缺少剂量、频次或给药途径",
                        "source_refs": [],
                    }
                ],
            }
        },
        "clinical_decision_facts": {},
        "flags": {"blocked": False, "insufficient_info": False},
    }


class MedicationOrderSafetyRuntimeTests(unittest.TestCase):
    def test_reasoning_schema_uses_runtime_consumed_fields(self) -> None:
        schema = _package_json("source/reasoning_schema.json")
        errors = validate_compiled_schema(
            schema,
            active_contract_ids=["pharmacy_l1_core_v0_contract"],
        )
        self.assertEqual(errors, [])
        unit = schema["reasoning_units"][0]

        self.assertNotIn("instructions", unit)
        self.assertEqual(unit["unit_type"], "review")
        self.assertTrue(unit.get("task_template"))
        self.assertTrue(unit.get("policy_notes"))
        self.assertEqual(unit["completion_policy"]["allow_insufficient_info"], True)
        self.assertEqual(unit["completion_policy"]["missing_evidence_action"], "downgrade_to_insufficient")
        self.assertTrue(all(item.get("check") for item in unit["checkpoints"]))
        self.assertTrue(all(item.get("required") for item in unit["fact_selectors"]))

    def test_runtime_bundle_embeds_source_reasoning_schema(self) -> None:
        source_schema = _package_json("source/reasoning_schema.json")
        runtime_bundle = _package_json("compiled/runtime_bundle.json")

        self.assertEqual(runtime_bundle["reasoning_schema"], source_schema)

    def test_load_skill_version_resolves_package_as_platform_prompt(self) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version

        state = {
            "review_types": ["medication_order_safety_review"],
            "runtime_options": {},
            "patient_facts": {},
            "clinical_decision_facts": {},
        }
        with (
            patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None),
            patch("app.graph.nodes.load_skill_version._find_auto_published_skill", return_value=_package_version_row()),
            patch(
                "app.graph.nodes.load_skill_version.resolve_case_skill_resources",
                return_value={
                    "skill_config": _package_json("source/skill_config.json"),
                    "resolved_rule_assets": [],
                    "reference_scope": {},
                    "resolved_data_sources": [],
                },
            ),
            patch("app.graph.nodes.load_skill_version.load_rule_citation_registry_from_db", return_value={}),
        ):
            out = load_skill_version(state, object())

        self.assertFalse(out.get("flags", {}).get("blocked", False), out.get("errors"))
        self.assertEqual(out["facts_contract_id"], "pharmacy_l1_core_v0_contract")
        meta = out["skill_meta_bundle"]["medication_order_safety_review"]
        self.assertEqual(meta["reasoning_mode"], "platform_prompt")
        self.assertEqual(meta["runtime_bundle_source"], "runtime_bundle")
        self.assertEqual(meta["reasoning_schema"]["reasoning_units"][0]["unit_id"], "medication_order_safety_v0_core")
        self.assertEqual(out["skill_config_bundle"]["medication_order_safety_review"]["run_contract"]["needs_case_pdf"], True)

    @patch(
        "app.graph.nodes.run_reasoning_units._call_llm",
        return_value=(
            json.dumps(
                {
                    "results": [
                        {
                            "id": "order_core_fields_and_renal_context",
                            "result": "insufficient",
                            "reasoning": "结论：[insufficient] 医嘱或肾功能上下文不足，无法判断用药安全性。",
                            "recommendation": "",
                            "severity": "信息不足",
                            "kb_query_hints": [],
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            {
                "parse_ok": True,
                "checkpoint_ids": ["order_core_fields_and_renal_context"],
                "batch_id": "1/1",
                "model_name": "unit-test",
            },
        ),
    )
    def test_run_reasoning_units_emits_insufficient_for_missing_order_context(self, _mock_call_llm) -> None:
        from app.graph.nodes.run_reasoning_units import run_reasoning_units

        state = _runtime_state()

        out = run_reasoning_units(state)

        self.assertTrue(out["platform_reasoning_executed"])
        findings = out.get("findings") or []
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["finding_type"], "insufficient_info")
        self.assertEqual(findings[0]["review_type"], "medication_order_safety_review")
        outcomes = out.get("unit_outcomes") or []
        self.assertEqual(outcomes[0]["status"], "insufficient")
        self.assertIn("medication_orders", outcomes[0]["selected_fact_paths"])
        self.assertIn("missingness", outcomes[0]["selected_fact_paths"])

    @patch(
        "app.graph.nodes.run_reasoning_units._call_llm",
        return_value=(
            json.dumps(
                {
                    "results": [
                        {
                            "id": "order_core_fields_and_renal_context",
                            "result": "issue",
                            "reasoning": "结论：[issue] 给药途径不合理。",
                            "recommendation": "调整给药途径。",
                            "severity": "中",
                            "kb_query_hints": [],
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            {
                "parse_ok": True,
                "checkpoint_ids": ["order_core_fields_and_renal_context"],
                "batch_id": "1/1",
                "model_name": "unit-test",
            },
        ),
    )
    def test_issue_without_direct_evidence_is_downgraded_to_insufficient(self, _mock_call_llm) -> None:
        from app.graph.nodes.run_reasoning_units import run_reasoning_units

        out = run_reasoning_units(_runtime_state())

        findings = out.get("findings") or []
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["finding_type"], "insufficient_info")
        self.assertFalse(findings[0].get("blocked"))
        self.assertIn("缺少病历原文证据", findings[0]["reasoning_path"])

    @patch(
        "app.graph.nodes.run_reasoning_units._call_llm",
        return_value=(
            json.dumps(
                {
                    "results": [
                        {
                            "id": "order_core_fields_and_renal_context",
                            "result": "issue",
                            "reasoning": "结论：[issue] 给药途径不合理。",
                            "recommendation": "调整给药途径。",
                            "severity": "中",
                            "evidence": "医嘱：头孢曲松 2g qd 口服。",
                            "kb_query_hints": [],
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            {
                "parse_ok": True,
                "checkpoint_ids": ["order_core_fields_and_renal_context"],
                "batch_id": "1/1",
                "model_name": "unit-test",
            },
        ),
    )
    def test_issue_with_direct_evidence_remains_issue(self, _mock_call_llm) -> None:
        from app.graph.nodes.run_reasoning_units import run_reasoning_units

        out = run_reasoning_units(_runtime_state())

        findings = out.get("findings") or []
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["finding_type"], "issue")
        trigger = findings[0]["trigger_conditions"][0]
        self.assertEqual(trigger["evidence_spans"], ["医嘱：头孢曲松 2g qd 口服。"])


if __name__ == "__main__":
    unittest.main()
