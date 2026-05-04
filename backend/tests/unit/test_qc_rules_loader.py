from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.qc_rules import loader
from app.qc_rules.checkers import get_checker, list_checker_types


def _rule_yaml(
    *,
    rule_code: str = "ER-TEMP",
    qc_type: str = "form_qc",
    is_active: bool = True,
    clinical_reviewer: str = "hospital_pilot",
    extra: str = "",
) -> str:
    return f"""
version: chart_qc_rules_v1
rules:
  - rule_code: {rule_code}
    qc_type: {qc_type}
    rule_name: temp
    rule_summary: temp
    severity: minor
    applicability:
      scope: listed_subtypes
      subtypes: [pathology_report]
      unknown_behavior: na
    is_active: {str(is_active).lower()}
    clinical_reviewer: "{clinical_reviewer}"
{extra}
"""


class TestQcRulesLoader(unittest.TestCase):
    def test_valid_seed_catalog_loads(self) -> None:
        catalog = loader.load_active_catalog(include_inactive=True)

        self.assertEqual(catalog["version"], "chart_qc_rules_v1")
        self.assertRegex(catalog["catalog_hash"], r"^[0-9a-f]{64}$")
        self.assertGreaterEqual(len(catalog["active_rules"]), 1)
        self.assertGreaterEqual(len(catalog["inactive_rules"]), 1)

    def test_active_only_vs_include_inactive(self) -> None:
        active_only = loader.load_active_catalog(include_inactive=False)
        with_inactive = loader.load_active_catalog(include_inactive=True)

        self.assertEqual(active_only["inactive_rules"], [])
        self.assertGreater(len(with_inactive["inactive_rules"]), 0)

    def test_catalog_paths_are_package_anchored_and_sorted(self) -> None:
        paths = loader._catalog_paths()  # noqa: SLF001

        self.assertEqual(paths, sorted(paths, key=lambda path: path.name))
        self.assertEqual(paths[0].parent, Path(loader.__file__).parent / "catalog")

    def test_catalog_hash_is_deterministic_and_changes_with_semantic_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "a.yaml"
            path.write_text(_rule_yaml(), encoding="utf-8")
            first = loader._compute_catalog_hash([path])  # noqa: SLF001
            self.assertEqual(first, loader._compute_catalog_hash([path]))  # noqa: SLF001
            path.write_text(_rule_yaml().replace("rule_name: temp", "rule_name:  temp"), encoding="utf-8")
            self.assertEqual(first, loader._compute_catalog_hash([path]))  # noqa: SLF001
            path.write_text(_rule_yaml(extra='catalog_published_at: "2026-05-03"\nproduction_status: draft_only\nclinical_signoff: pending\n'), encoding="utf-8")
            self.assertEqual(first, loader._compute_catalog_hash([path]))  # noqa: SLF001
            path.write_text(_rule_yaml(rule_code="ER-TEMP-2"), encoding="utf-8")
            self.assertNotEqual(first, loader._compute_catalog_hash([path]))  # noqa: SLF001

    def test_na_is_suppressed_without_reason_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(
                _rule_yaml(extra="    na_is_suppressed: true\n"),
                encoding="utf-8",
            )
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaises(ValueError):
                    loader.load_active_catalog()

    def test_invalid_qc_type_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(_rule_yaml(qc_type="cross"), encoding="utf-8")
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaises(ValueError):
                    loader.load_active_catalog()

    def test_invalid_applicability_scope_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(
                _rule_yaml().replace("scope: listed_subtypes", "scope: listed_subtype"),
                encoding="utf-8",
            )
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaises(ValueError):
                    loader.load_active_catalog()

    def test_invalid_evidence_policy_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(_rule_yaml(extra="    evidence_policy: fuzzy\n"), encoding="utf-8")
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaises(ValueError):
                    loader.load_active_catalog()

    def test_invalid_confidence_threshold_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(_rule_yaml(extra="    confidence_threshold: 1.5\n"), encoding="utf-8")
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaises(ValueError):
                    loader.load_active_catalog()

    def test_invalid_negative_signals_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(_rule_yaml(extra="    negative_signals: ['']\n"), encoding="utf-8")
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaises(ValueError):
                    loader.load_active_catalog()

    def test_invalid_required_documents_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(_rule_yaml(extra="    required_documents: ['']\n"), encoding="utf-8")
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaises(ValueError):
                    loader.load_active_catalog()

    def test_extended_chart_qc_rule_fields_are_normalized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(
                _rule_yaml(
                    extra="""    determinability: pdf_deterministic
    checker_type: timeline_delta
    required_facts: [timeline_events.admission_time, timeline_events.admission_record_completed_at]
    case_evidence_requirement: section_quote_or_time_anchor
    standard_evidence_requirement: rule_catalog_entry
    system_data_requirement: [his_order]
    fallback_status: insufficient_info
    report_bucket: confirmed_issue
    section_roles: [admission_record]
    single_reject: true
"""
                ),
                encoding="utf-8",
            )
            with patch.object(loader, "_CATALOG_DIR", root):
                catalog = loader.load_active_catalog()

        rule = catalog["active_rules"][0]
        self.assertEqual(rule["determinability"], "pdf_deterministic")
        self.assertEqual(rule["checker_type"], "timeline_delta")
        self.assertEqual(rule["required_facts"], ["timeline_events.admission_time", "timeline_events.admission_record_completed_at"])
        self.assertEqual(rule["case_evidence_requirement"], "section_quote_or_time_anchor")
        self.assertEqual(rule["standard_evidence_requirement"], "rule_catalog_entry")
        self.assertEqual(rule["system_data_requirement"], ["his_order"])
        self.assertEqual(rule["fallback_status"], "insufficient_info")
        self.assertEqual(rule["report_bucket"], "confirmed_issue")
        self.assertEqual(rule["section_roles"], ["admission_record"])
        self.assertTrue(rule["single_reject"])

    def test_invalid_extended_catalog_enum_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(_rule_yaml(extra="    determinability: maybe_pdf\n"), encoding="utf-8")
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaisesRegex(ValueError, "invalid determinability"):
                    loader.load_active_catalog()

    def test_extended_catalog_enum_failures_cover_all_registry_fields(self) -> None:
        cases = [
            (_rule_yaml().replace("severity: minor", "severity: impossible"), "invalid severity"),
            (_rule_yaml(extra="    case_evidence_requirement: hallucinated_span\n"), "invalid case_evidence_requirement"),
            (_rule_yaml(extra="    standard_evidence_requirement: random_doc\n"), "invalid standard_evidence_requirement"),
            (_rule_yaml(extra="    system_data_requirement: [unknown_system]\n"), "invalid system_data_requirement"),
            (_rule_yaml(extra="    fallback_status: maybe_later\n"), "invalid fallback_status"),
            (_rule_yaml(extra="    report_bucket: misc_bucket\n"), "invalid report_bucket"),
        ]
        for yaml_text, pattern in cases:
            with self.subTest(pattern=pattern), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "a.yaml").write_text(yaml_text, encoding="utf-8")
                with patch.object(loader, "_CATALOG_DIR", root):
                    with self.assertRaisesRegex(ValueError, pattern):
                        loader.load_active_catalog()

    def test_unregistered_checker_type_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(_rule_yaml(extra="    checker_type: missing_checker\n"), encoding="utf-8")
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaisesRegex(ValueError, "unregistered checker_type"):
                    loader.load_active_catalog()

    def test_presence_check_parameters_reject_unknown_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(
                _rule_yaml(
                    extra="""    checker_type: presence_check
    required_facts: [field_atoms.field_name, field_atoms.field_value]
    parameters:
      required_fields_names: [姓名]
"""
                ),
                encoding="utf-8",
            )
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaisesRegex(ValueError, "invalid checker parameter: required_fields_names"):
                    loader.load_active_catalog()

    def test_presence_check_parameters_normalize_required_field_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(
                _rule_yaml(
                    extra="""    checker_type: presence_check
    required_facts: [field_atoms.field_name, field_atoms.field_value]
    parameters:
      required_field_names: [姓名, 性别]
      evidence_refs: [field_atoms.field_name, field_atoms.field_value]
"""
                ),
                encoding="utf-8",
            )
            with patch.object(loader, "_CATALOG_DIR", root):
                catalog = loader.load_active_catalog()

        self.assertEqual(
            catalog["active_rules"][0]["parameters"],
            {
                "required_field_names": ["姓名", "性别"],
                "evidence_refs": ["field_atoms.field_name", "field_atoms.field_value"],
            },
        )

    def test_required_facts_must_reference_group_subfield(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(_rule_yaml(extra="    required_facts: [admission_time]\n"), encoding="utf-8")
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaisesRegex(ValueError, "group.sub_field"):
                    loader.load_active_catalog()

    def test_section_roles_must_exist_in_section_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(_rule_yaml(extra="    section_roles: [first_course_record]\n"), encoding="utf-8")
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaisesRegex(ValueError, "invalid section_role: first_course_record"):
                    loader.load_active_catalog()

    def test_checker_registry_exposes_timeline_delta(self) -> None:
        self.assertIn("timeline_delta", list_checker_types())
        checker = get_checker("timeline_delta")
        self.assertIsNotNone(checker)
        assert checker is not None
        self.assertIn("timeline_events.admission_time", checker.supported_fact_refs)

    def test_timeline_delta_checker_evaluates_delta(self) -> None:
        checker = get_checker("timeline_delta")
        assert checker is not None
        result = checker.function(
            {
                "facts": {
                    "timeline_events": {
                        "admission_time": "2026-05-04T08:00:00",
                        "admission_record_completed_at": "2026-05-04T10:30:00",
                    }
                },
                "parameters": {"max_delta_minutes": 120},
            }
        )

        self.assertEqual(result["status"], "fail")
        self.assertGreater(result["delta_minutes"], 120)

    def test_presence_check_evaluates_required_facts(self) -> None:
        checker = get_checker("presence_check")
        assert checker is not None

        passing = checker.function(
            {
                "facts": {"document_inventory": {"document_present": True}},
                "required_facts": ["document_inventory.document_present"],
            }
        )
        failing = checker.function(
            {
                "facts": {"field_atoms": [{"field_name": "姓名", "field_value": ""}]},
                "required_facts": ["field_atoms.field_name", "field_atoms.field_value"],
            }
        )

        self.assertEqual(passing["status"], "pass")
        self.assertEqual(passing["evidence_refs"], ["document_inventory.document_present"])
        self.assertEqual(failing["status"], "fail")
        self.assertIn("field_atoms.field_value", failing["evidence_refs"])

    def test_presence_check_evaluates_required_field_names(self) -> None:
        checker = get_checker("presence_check")
        assert checker is not None

        passing = checker.function(
            {
                "facts": {
                    "field_atoms": [
                        {"field_name": "姓名", "field_value": "合成患者"},
                        {"field_name": "性别", "field_value": "女"},
                    ]
                },
                "parameters": {"required_field_names": ["姓名", "性别"]},
                "required_facts": ["field_atoms.field_name", "field_atoms.field_value"],
            }
        )
        missing = checker.function(
            {
                "facts": {"field_atoms": [{"field_name": "姓名", "field_value": "合成患者"}]},
                "parameters": {"required_field_names": ["姓名", "性别"]},
                "required_facts": ["field_atoms.field_name", "field_atoms.field_value"],
            }
        )
        unknown_dict = checker.function(
            {
                "facts": {"field_atoms": {"raw_text": "姓名：合成患者"}},
                "required_facts": ["field_atoms.field_value"],
            }
        )

        self.assertEqual(passing["status"], "pass")
        self.assertEqual(passing["evidence_refs"], ["field_atoms.field_name", "field_atoms.field_value"])
        self.assertEqual(missing["status"], "fail")
        self.assertIn("missing=性别", missing["detail"])
        self.assertEqual(unknown_dict["status"], "insufficient_info")

    def test_signature_presence_checker_evaluates_signature_fact(self) -> None:
        checker = get_checker("signature_presence")
        assert checker is not None

        result = checker.function(
            {
                "facts": {"signature_facts": {"doctor_signature_present": False}},
            }
        )

        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["evidence_refs"], ["signature_facts.doctor_signature_present"])

    def test_duplicate_active_rule_code_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(_rule_yaml(rule_code="ER-DUP"), encoding="utf-8")
            (root / "b.yaml").write_text(_rule_yaml(rule_code="ER-DUP"), encoding="utf-8")
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaises(ValueError):
                    loader.load_active_catalog()

    def test_active_pending_reviewer_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(
                _rule_yaml(is_active=True, clinical_reviewer="pending"),
                encoding="utf-8",
            )
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaises(ValueError):
                    loader.load_active_catalog()

    def test_active_legacy_reviewer_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(
                _rule_yaml(is_active=True, clinical_reviewer="legacy_p1_a3"),
                encoding="utf-8",
            )
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaises(ValueError):
                    loader.load_active_catalog()

    def test_active_shadow_only_reason_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(
                _rule_yaml(extra='    shadow_only_reason: "seed only"\n'),
                encoding="utf-8",
            )
            with patch.object(loader, "_CATALOG_DIR", root):
                with self.assertRaises(ValueError):
                    loader.load_active_catalog()

    def test_non_chart_rule_can_use_payload_rule_type_without_top_level_qc_type(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.yaml").write_text(
                """
version: chart_qc_rules_v1
rules:
  - rule_code: PA-TEMP
    capability_type: pharma_analysis
    rule_name: temp
    rule_summary: temp
    severity: minor
    applicability:
      scope: unscoped
    is_active: true
    clinical_reviewer: "hospital_pilot"
    payload:
      rule_type: medication_safety
""",
                encoding="utf-8",
            )
            with patch.object(loader, "_CATALOG_DIR", root):
                catalog = loader.load_active_catalog()
        self.assertEqual(catalog["active_rules"][0]["capability_type"], "pharma_analysis")
        self.assertEqual(catalog["active_rules"][0]["qc_type"], "medication_safety")

    def test_augment_skill_bundle_is_pure_and_uses_catalog_rules(self) -> None:
        original = {"rules": [{"rule_id": "legacy"}], "name": "chart"}
        catalog = {"version": "v", "catalog_hash": "h", "active_rules": [{"rule_code": "ER-A"}], "inactive_rules": []}

        augmented = loader.augment_skill_bundle(original, catalog)

        self.assertEqual(original, {"rules": [{"rule_id": "legacy"}], "name": "chart"})
        self.assertEqual(augmented["rules"], [{"rule_id": "legacy"}])
        self.assertEqual(augmented["catalog_rules"], [{"rule_code": "ER-A"}])


if __name__ == "__main__":
    unittest.main()
