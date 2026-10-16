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
ORDER_CP_ID = "order_core_fields_source_backed"
RENAL_CP_ID = "renal_dose_context_source_backed"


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


def _complete_order_patient_facts(missingness: list[dict] | None = None) -> dict:
    return {
        "pharmacy_core": {
            "patient_basics": {"age_years": 67, "sex": "male", "weight_kg": 70},
            "medication_orders": [
                {
                    "raw_name": "头孢曲松",
                    "dose_text": "2g",
                    "frequency": "qd",
                    "route": "口服",
                    "source_refs": [{"quote": "医嘱：头孢曲松 2g qd 口服。"}],
                }
            ],
            "key_labs": [
                {
                    "name": "Scr",
                    "value": "70",
                    "unit": "umol/L",
                    "source_refs": [{"quote": "Scr 70 umol/L"}],
                }
            ],
            "missingness": list(missingness or []),
        }
    }


def _subset_order_patient_facts() -> dict:
    patient_facts = _complete_order_patient_facts(
        missingness=[
            {
                "key": "missing_medication_order_core_fields",
                "status": "unknown",
                "related_path": "patient_facts.pharmacy_core.medication_orders.med_1",
                "detail": "第二条医嘱缺少频次或给药途径",
                "source_refs": [],
            }
        ]
    )
    patient_facts["pharmacy_core"]["medication_orders"].append(
        {
            "raw_name": "阿司匹林",
            "dose_text": "100mg",
            "frequency": "",
            "route": "",
            "source_refs": [{"quote": "阿司匹林 100mg"}],
        }
    )
    return patient_facts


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
                        "key": "missing_age",
                        "status": "unknown",
                        "related_path": "patient_facts.pharmacy_core.patient_basics.age_years",
                        "detail": "缺少年龄",
                        "source_refs": [],
                    },
                    {
                        "key": "missing_sex",
                        "status": "unknown",
                        "related_path": "patient_facts.pharmacy_core.patient_basics.sex",
                        "detail": "缺少性别",
                        "source_refs": [],
                    },
                    {
                        "key": "missing_weight",
                        "status": "unknown",
                        "related_path": "patient_facts.pharmacy_core.patient_basics.weight_kg",
                        "detail": "缺少体重",
                        "source_refs": [],
                    },
                    {
                        "key": "missing_renal_function_lab",
                        "status": "unknown",
                        "related_path": "patient_facts.pharmacy_core.key_labs",
                        "detail": "缺少 Scr/Cr/eGFR/CrCl 等肾功能证据",
                        "source_refs": [],
                    },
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


def _finding_for(out: dict, checkpoint_id: str) -> dict:
    for finding in out.get("findings") or []:
        if finding.get("_checkpoint_id") == checkpoint_id:
            return finding
    raise AssertionError(f"missing finding for checkpoint {checkpoint_id}: {out.get('findings')!r}")


def _insufficient_result(checkpoint_id: str, text: str = "信息不足") -> dict:
    return {
        "id": checkpoint_id,
        "result": "insufficient",
        "reasoning": f"结论：[insufficient] {text}",
        "recommendation": "",
        "severity": "信息不足",
        "kb_query_hints": [],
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
        self.assertEqual(
            [item["id"] for item in unit["checkpoints"]],
            [ORDER_CP_ID, RENAL_CP_ID],
        )
        self.assertEqual(
            unit["checkpoints"][0]["required_absent_missingness_keys"],
            ["missing_medication_order_core_fields"],
        )
        self.assertEqual(
            unit["checkpoints"][0]["complete_order_subset_policy"],
            {
                "enabled": True,
                "eligible_order_scope": "complete_source_backed_orders_only",
                "excluded_order_result": "insufficient_info",
                "missingness_key": "missing_medication_order_core_fields",
            },
        )
        self.assertEqual(
            unit["checkpoints"][0]["pilot_evidence_seed_ref"],
            "source/rule_pack.json#/rules/MOS-V0-001/pilot_evidence_seed",
        )
        self.assertEqual(
            unit["checkpoints"][1]["required_absent_missingness_keys"],
            ["missing_age", "missing_sex", "missing_weight", "missing_renal_function_lab"],
        )
        self.assertEqual(
            unit["checkpoints"][1]["pilot_evidence_seed_ref"],
            "source/rule_pack.json#/rules/MOS-V0-002/pilot_evidence_seed",
        )
        self.assertTrue(all(item.get("required") for item in unit["fact_selectors"]))
        self.assertIn("pilot_evidence_seed", unit["policy_notes"])

    def test_rule_pack_declares_prompt_only_seed_rules(self) -> None:
        rule_pack = _package_json("source/rule_pack.json")

        rules_by_id = {item["rule_id"]: item for item in rule_pack["rules"]}
        self.assertEqual(set(rules_by_id), {"MOS-V0-001", "MOS-V0-002"})
        self.assertEqual(
            rules_by_id["MOS-V0-001"]["required_order_fields"],
            ["raw_name", "dose_text", "frequency", "route"],
        )
        self.assertEqual(
            rules_by_id["MOS-V0-001"]["required_absent_missingness_keys"],
            ["missing_medication_order_core_fields"],
        )
        self.assertTrue(rules_by_id["MOS-V0-001"]["complete_order_subset_policy"]["enabled"])
        self.assertEqual(
            rules_by_id["MOS-V0-001"]["complete_order_subset_policy"]["eligible_order_scope"],
            "complete_source_backed_orders_only",
        )
        self.assertEqual(
            rules_by_id["MOS-V0-002"]["required_absent_missingness_keys"],
            ["missing_age", "missing_sex", "missing_weight", "missing_renal_function_lab"],
        )
        self.assertFalse(rules_by_id["MOS-V0-001"]["runtime_enabled"])
        self.assertFalse(rules_by_id["MOS-V0-001"]["emits_finding"])
        self.assertFalse(rules_by_id["MOS-V0-002"]["runtime_enabled"])
        self.assertFalse(rules_by_id["MOS-V0-002"]["emits_finding"])
        order_seed = rules_by_id["MOS-V0-001"]["pilot_evidence_seed"]
        renal_seed = rules_by_id["MOS-V0-002"]["pilot_evidence_seed"]
        self.assertFalse(order_seed["runtime_enabled"])
        self.assertFalse(renal_seed["runtime_enabled"])
        self.assertEqual(order_seed["seed_kind"], "prompt_evidence_boundary")
        self.assertEqual(renal_seed["seed_kind"], "prompt_evidence_boundary")
        self.assertIn("patient_facts.pharmacy_core.medication_orders[].source_refs", order_seed["evidence_inputs"])
        self.assertIn("patient_facts.pharmacy_core.key_labs[].source_refs", renal_seed["evidence_inputs"])
        self.assertIn("No DDI or indication review.", renal_seed["explicit_non_goals"])

    def test_runtime_bundle_embeds_source_reasoning_schema(self) -> None:
        source_schema = _package_json("source/reasoning_schema.json")
        runtime_bundle = _package_json("compiled/runtime_bundle.json")

        self.assertEqual(runtime_bundle["reasoning_schema"], source_schema)










if __name__ == "__main__":
    unittest.main()
