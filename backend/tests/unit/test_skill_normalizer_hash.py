from __future__ import annotations

import sys
import unittest
import json
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.hash import (
    compute_method_compile_hash,
    compute_method_compile_hash_v2,
    get_mappings_snapshot_hash,
)
from app.services.skill_authoring_service import load_facts_contract_preset


class TestSkillNormalizerHash(unittest.TestCase):
    def test_hash_is_stable_for_same_inputs(self) -> None:
        payload = {"reasoning_units": [{"unit_id": "u1", "checkpoints": [{"id": "c1"}]}]}
        section_schema = {"schema_id": "s1"}
        facts_contract = {"contract_id": "f1"}

        h1 = compute_method_compile_hash(payload, section_schema_json=section_schema, facts_contract_json=facts_contract)
        h2 = compute_method_compile_hash(payload, section_schema_json=section_schema, facts_contract_json=facts_contract)

        self.assertEqual(h1, h2)

    def test_hash_changes_when_reasoning_or_contract_inputs_change(self) -> None:
        base_reasoning = {"reasoning_units": [{"unit_id": "u1"}]}
        changed_reasoning = {"reasoning_units": [{"unit_id": "u2"}]}
        base_section = {"schema_id": "s1"}
        changed_section = {"schema_id": "s2"}
        base_contract = {"contract_id": "f1"}
        changed_contract = {"contract_id": "f2"}

        base = compute_method_compile_hash(base_reasoning, section_schema_json=base_section, facts_contract_json=base_contract)
        self.assertNotEqual(
            base,
            compute_method_compile_hash(changed_reasoning, section_schema_json=base_section, facts_contract_json=base_contract),
        )
        self.assertNotEqual(
            base,
            compute_method_compile_hash(base_reasoning, section_schema_json=changed_section, facts_contract_json=base_contract),
        )
        self.assertNotEqual(
            base,
            compute_method_compile_hash(base_reasoning, section_schema_json=base_section, facts_contract_json=changed_contract),
        )

    def test_mappings_snapshot_hash_changes_when_mapping_changes(self) -> None:
        baseline = get_mappings_snapshot_hash()
        with patch("app.services.skill_normalizer.hash.SECTION_NAME_MAP", {"医嘱单": "orders", "新增": "new_role"}):
            mutated = get_mappings_snapshot_hash()

        self.assertNotEqual(baseline, mutated)

    def test_v2_hash_includes_catalog_contract_template_and_checker_inputs(self) -> None:
        payload = {"reasoning_units": [{"unit_id": "u1"}]}
        base = compute_method_compile_hash_v2(
            payload,
            section_schema_json={"schema_id": "s1"},
            catalog_hash="catalog-a",
            facts_contract_hash="contract-a",
            report_template_hash="template-a",
            checker_registry_version="checkers-v1",
        )

        self.assertNotEqual(
            base,
            compute_method_compile_hash_v2(
                payload,
                section_schema_json={"schema_id": "s1"},
                catalog_hash="catalog-b",
                facts_contract_hash="contract-a",
                report_template_hash="template-a",
                checker_registry_version="checkers-v1",
            ),
        )
        self.assertNotEqual(
            base,
            compute_method_compile_hash_v2(
                payload,
                section_schema_json={"schema_id": "s1"},
                catalog_hash="catalog-a",
                facts_contract_hash="contract-b",
                report_template_hash="template-a",
                checker_registry_version="checkers-v1",
            ),
        )
        self.assertNotEqual(
            base,
            compute_method_compile_hash_v2(
                payload,
                section_schema_json={"schema_id": "s1"},
                catalog_hash="catalog-a",
                facts_contract_hash="contract-a",
                report_template_hash="template-b",
                checker_registry_version="checkers-v1",
            ),
        )
        self.assertNotEqual(
            base,
            compute_method_compile_hash_v2(
                payload,
                section_schema_json={"schema_id": "s1"},
                catalog_hash="catalog-a",
                facts_contract_hash="contract-a",
                report_template_hash="template-a",
                checker_registry_version="checkers-v2",
            ),
        )

    def test_v2_hash_rejects_missing_required_hash_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, "catalog_hash_required"):
            compute_method_compile_hash_v2(
                {"reasoning_units": []},
                catalog_hash="",
                facts_contract_hash="contract-a",
                report_template_hash="template-a",
                checker_registry_version="checkers-v1",
            )

    def test_chart_qc_v2_contract_shell_declares_required_groups_and_provenance(self) -> None:
        contract_dir = (
            Path(__file__).resolve().parents[2]
            / "app"
            / "chart_platform"
            / "presets"
            / "facts_contracts"
            / "chart_qc_inpatient_v2"
        )
        manifest = json.loads((contract_dir / "manifest.json").read_text(encoding="utf-8"))
        fact_groups = json.loads((contract_dir / "fact_groups.json").read_text(encoding="utf-8"))

        self.assertEqual(manifest["contract_id"], "chart_qc_inpatient_v2")
        self.assertEqual(fact_groups["contract_id"], "chart_qc_inpatient_v2")
        expected_groups = set(manifest["required_fact_groups"])
        actual_groups = {group["key"] for group in fact_groups["fact_groups"]}
        self.assertEqual(expected_groups, actual_groups)
        self.assertEqual(
            {
                "page_no",
                "section_id",
                "source_anchor",
                "char_range_start",
                "char_range_end",
                "source_file_id",
            },
            set(fact_groups["provenance_schema"]["required"]),
        )
        sub_fields = {
            f"{group['key']}.{sub_field['name']}"
            for group in fact_groups["fact_groups"]
            for sub_field in group["sub_fields"]
        }
        self.assertIn("timeline_events.admission_time", sub_fields)
        self.assertIn("timeline_events.admission_record_completed_at", sub_fields)
        self.assertIn("signature_facts.doctor_signature_present", sub_fields)
        self.assertIn("consent_chain.consent_signed_before_event", sub_fields)

    def test_chart_qc_v2_authoring_bundle_loads_fact_groups_file(self) -> None:
        contract = load_facts_contract_preset("chart_qc_inpatient_v2")

        self.assertEqual(contract["contract_id"], "chart_qc_inpatient_v2")
        self.assertEqual(
            set(contract["required_fact_groups"]),
            {group["key"] for group in contract["fact_groups"]},
        )
        self.assertIn("page_no", contract["provenance_schema"]["required"])


if __name__ == "__main__":
    unittest.main()
