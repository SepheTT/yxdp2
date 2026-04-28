from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.hash import compute_method_compile_hash, get_mappings_snapshot_hash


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


if __name__ == "__main__":
    unittest.main()
