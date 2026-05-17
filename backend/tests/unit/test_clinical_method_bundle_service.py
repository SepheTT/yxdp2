from __future__ import annotations

import unittest

from app.services.clinical_method_bundle_service import (
    build_clinical_method_bundle,
    normalize_reasoning_schema_execution_mode,
    resolve_clinical_runtime_context,
    resolve_deterministic_hint_policy,
)


class TestClinicalMethodBundleService(unittest.TestCase):
    def _authoring_bundle(self) -> dict:
        return {
            "facts_contract": {
                "outputs": [
                    {
                        "checklist_category": "病案首页",
                        "checklist": {
                            "items": [
                                {
                                    "id": "SD-001",
                                    "field": "出院时间",
                                    "check": "出院时间是否完整",
                                }
                            ]
                        },
                    }
                ]
            }
        }

    def _reasoning_schema(self) -> dict:
        return {
            "schema_version": "reasoning_schema_v0",
            "reasoning_units": [
                {
                    "unit_id": "sd_homepage",
                    "unit_name": "病案首页",
                    "unit_type": "review",
                    "checkpoints": [
                        {
                            "id": "SD-001",
                            "check": "出院时间是否完整",
                            "severity": "严重缺陷",
                            "source": "shandong_checklist",
                        }
                    ],
                }
            ],
        }

    def test_normalize_reasoning_schema_auto_enables_hybrid_mode(self) -> None:
        normalized = normalize_reasoning_schema_execution_mode(
            self._reasoning_schema(),
            authoring_bundle=self._authoring_bundle(),
        )

        self.assertEqual(normalized.get("execution_mode"), "hybrid_deterministic_first")
        self.assertEqual(
            (normalized.get("deterministic_hint_policy") or {}).get("fail_confidence_min"),
            "high",
        )

    def test_explicit_execution_mode_is_preserved(self) -> None:
        explicit = self._reasoning_schema()
        explicit["execution_mode"] = "platform_prompt"

        normalized = normalize_reasoning_schema_execution_mode(
            explicit,
            authoring_bundle=self._authoring_bundle(),
        )

        self.assertEqual(normalized.get("execution_mode"), "platform_prompt")
        self.assertIsNone(normalized.get("deterministic_hint_policy"))

    def test_build_bundle_persists_inferred_hybrid_mode(self) -> None:
        bundle = build_clinical_method_bundle(
            review_type="chart_qc_case_review",
            capability_type="chart_qc",
            clinical_intent="山东 chart QC",
            logic_notes="",
            facts_contract=self._authoring_bundle()["facts_contract"],
            reasoning_schema=self._reasoning_schema(),
        )

        reasoning_schema = bundle.get("reasoning_schema") or {}
        self.assertEqual(reasoning_schema.get("execution_mode"), "hybrid_deterministic_first")
        self.assertEqual(
            (reasoning_schema.get("deterministic_hint_policy") or {}).get("unresolved_action"),
            "fallback_to_llm",
        )

    def test_runtime_context_preserves_clinical_dictionaries(self) -> None:
        dictionaries = {"drug_classes": {"classes": {"PPI": {"canonical_aliases": {"x": "X"}}}}}

        context = resolve_clinical_runtime_context(
            review_type="ppi_medication_review",
            capability_type="medication_analysis",
            runtime_bundle={
                "bundle_type": "clinical_method_bundle",
                "review_type": "ppi_medication_review",
                "runtime_adapter": "clinical_table_batch",
                "facts_contract": {"contract_id": "ppi_prescription_facts_v1"},
                "report_template": {"template_id": "table_batch_report_v1"},
                "authoring_meta": {"preset_refs": {}},
                "clinical_dictionaries": dictionaries,
            },
        )

        self.assertEqual(context["authoring_bundle"]["clinical_dictionaries"], dictionaries)
        self.assertEqual(context["runtime_adapter"], "clinical_table_batch")

    def test_authoring_bundle_preserves_clinical_table_batch_runtime_adapter(self) -> None:
        context = resolve_clinical_runtime_context(
            review_type="ppi_medication_review",
            capability_type="medication_analysis",
            authoring_bundle={
                "runtime_adapter": "clinical_table_batch",
                "facts_contract": {"contract_id": "ppi_prescription_facts_v1"},
                "report_template": {"template_id": "table_batch_report_v1"},
                "authoring_meta": {"preset_refs": {}},
            },
        )

        self.assertEqual(context["runtime_adapter"], "clinical_table_batch")
        self.assertEqual(context["clinical_mode"], "clinical_case")

    def test_resolve_policy_missing_enabled_uses_policy_thresholds(self) -> None:
        schema = {
            "deterministic_hint_policy": {
                "hint_source": "document_field_hints",
                "fail_confidence_min": "medium",
                "pass_confidence_min": "high",
                "unresolved_action": "fallback_to_llm",
            }
        }

        policy = resolve_deterministic_hint_policy(schema)

        self.assertTrue(policy.get("enabled"))
        self.assertEqual(policy.get("policy_source"), "policy")
        self.assertEqual(policy.get("fail_confidence_min"), "medium")
        self.assertEqual(policy.get("pass_confidence_min"), "high")
        self.assertEqual(policy.get("warnings"), [])

    def test_resolve_policy_false_enabled_warns_but_runtime_enables(self) -> None:
        schema = {
            "execution_mode": "hybrid_deterministic_first",
            "deterministic_hint_policy": {
                "enabled": False,
                "hint_source": "document_field_hints",
                "fail_confidence_min": "high",
                "pass_confidence_min": "medium",
                "unresolved_action": "fallback_to_llm",
            },
        }

        policy = resolve_deterministic_hint_policy(schema)

        self.assertTrue(policy.get("enabled"))
        self.assertIn(
            "deterministic_hint_policy.enabled_false_ignored",
            {item.get("code") for item in policy.get("warnings") or []},
        )
        self.assertIn(
            "policy_disabled_explicit",
            {item.get("event") for item in policy.get("audit_events") or []},
        )
        self.assertEqual((policy.get("audit_events") or [])[0].get("policy_source"), "policy")

    def test_publish_validation_rejects_false_or_invalid_enabled(self) -> None:
        for enabled in (False, 0, "", "true"):
            schema = self._reasoning_schema()
            schema["execution_mode"] = "hybrid_deterministic_first"
            schema["deterministic_hint_policy"] = {
                "enabled": enabled,
                "hint_source": "document_field_hints",
            }

            with self.subTest(enabled=enabled):
                with self.assertRaisesRegex(ValueError, "enabled must be the boolean true"):
                    normalize_reasoning_schema_execution_mode(
                        schema,
                        authoring_bundle=self._authoring_bundle(),
                        validate_deterministic_policy=True,
                    )

    def test_resolve_policy_invalid_enabled_type_does_not_emit_disabled_audit(self) -> None:
        schema = {
            "deterministic_hint_policy": {
                "enabled": "true",
                "hint_source": "document_field_hints",
                "unresolved_action": "fallback_to_llm",
            }
        }

        policy = resolve_deterministic_hint_policy(schema)

        self.assertTrue(policy.get("enabled"))
        self.assertIn(
            "deterministic_hint_policy.enabled_type_invalid",
            {item.get("code") for item in policy.get("warnings") or []},
        )
        self.assertNotIn(
            "policy_disabled_explicit",
            {item.get("event") for item in policy.get("audit_events") or []},
        )

    def test_resolve_policy_reports_unknown_key(self) -> None:
        schema = {
            "deterministic_hint_policy": {
                "enabled": True,
                "hint_source": "document_field_hints",
                "fail_min_confidence": "low",
            }
        }

        policy = resolve_deterministic_hint_policy(schema)

        self.assertIn(
            "deterministic_hint_policy.unknown_key",
            {item.get("code") for item in policy.get("warnings") or []},
        )

    def test_publish_validation_rejects_invalid_hint_source(self) -> None:
        schema = self._reasoning_schema()
        schema["execution_mode"] = "hybrid_deterministic_first"
        schema["deterministic_hint_policy"] = {
            "enabled": True,
            "hint_source": "other_hint_source",
        }

        with self.assertRaisesRegex(ValueError, "hint_source must be document_field_hints"):
            normalize_reasoning_schema_execution_mode(
                schema,
                authoring_bundle=self._authoring_bundle(),
                validate_deterministic_policy=True,
            )

    def test_publish_validation_rejects_invalid_confidence_thresholds(self) -> None:
        for field_name in ("fail_confidence_min", "pass_confidence_min"):
            schema = self._reasoning_schema()
            schema["execution_mode"] = "hybrid_deterministic_first"
            schema["deterministic_hint_policy"] = {
                "enabled": True,
                "hint_source": "document_field_hints",
                "fail_confidence_min": "high",
                "pass_confidence_min": "medium",
                field_name: "very_high",
                "unresolved_action": "fallback_to_llm",
            }

            with self.subTest(field_name=field_name):
                with self.assertRaisesRegex(ValueError, f"{field_name} must be one of"):
                    normalize_reasoning_schema_execution_mode(
                        schema,
                        authoring_bundle=self._authoring_bundle(),
                        validate_deterministic_policy=True,
                    )

    def test_publish_validation_rejects_invalid_unresolved_action(self) -> None:
        schema = self._reasoning_schema()
        schema["execution_mode"] = "hybrid_deterministic_first"
        schema["deterministic_hint_policy"] = {
            "enabled": True,
            "hint_source": "document_field_hints",
            "unresolved_action": "block",
        }

        with self.assertRaisesRegex(ValueError, "unresolved_action must be fallback_to_llm"):
            normalize_reasoning_schema_execution_mode(
                schema,
                authoring_bundle=self._authoring_bundle(),
                validate_deterministic_policy=True,
            )

    def test_publish_validation_rejects_unknown_policy_keys(self) -> None:
        schema = self._reasoning_schema()
        schema["execution_mode"] = "hybrid_deterministic_first"
        schema["deterministic_hint_policy"] = {
            "enabled": True,
            "hint_source": "document_field_hints",
            "fail_min_confidence": "low",
        }

        with self.assertRaisesRegex(ValueError, "unknown keys"):
            normalize_reasoning_schema_execution_mode(
                schema,
                authoring_bundle=self._authoring_bundle(),
                validate_deterministic_policy=True,
            )


if __name__ == "__main__":
    unittest.main()
