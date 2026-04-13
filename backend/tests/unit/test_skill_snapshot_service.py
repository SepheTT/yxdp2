"""Phase B tests: skill_snapshot_service."""
import json
import unittest

from app.services.skill_snapshot_service import diff_reasoning_schemas


class TestDiffReasoningSchemas(unittest.TestCase):
    def test_no_changes(self):
        schema = {"reasoning_units": [
            {"unit_id": "u1", "unit_name": "Unit 1", "unit_type": "review",
             "task_template": "check this", "policy_notes": "be strict",
             "checkpoints": [{"id": "CP-01", "check": "test"}],
             "section_selectors": [], "fact_selectors": []},
        ]}
        result = diff_reasoning_schemas(schema, schema)
        self.assertEqual(result["units_added"], [])
        self.assertEqual(result["units_removed"], [])
        self.assertEqual(result["units_changed"], [])

    def test_unit_added(self):
        a = {"reasoning_units": [{"unit_id": "u1", "unit_name": "U1"}]}
        b = {"reasoning_units": [{"unit_id": "u1", "unit_name": "U1"}, {"unit_id": "u2", "unit_name": "U2"}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(result["units_added"], ["u2"])
        self.assertEqual(result["units_removed"], [])

    def test_unit_removed(self):
        a = {"reasoning_units": [{"unit_id": "u1"}, {"unit_id": "u2"}]}
        b = {"reasoning_units": [{"unit_id": "u1"}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(result["units_removed"], ["u2"])
        self.assertEqual(result["units_added"], [])

    def test_checkpoint_changed(self):
        a = {"reasoning_units": [{"unit_id": "u1", "checkpoints": [{"id": "CP-01", "check": "old text"}]}]}
        b = {"reasoning_units": [{"unit_id": "u1", "checkpoints": [{"id": "CP-01", "check": "new text"}]}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(len(result["units_changed"]), 1)
        self.assertIn("checkpoint CP-01 changed", result["units_changed"][0]["changes"])

    def test_checkpoint_added(self):
        a = {"reasoning_units": [{"unit_id": "u1", "checkpoints": [{"id": "CP-01"}]}]}
        b = {"reasoning_units": [{"unit_id": "u1", "checkpoints": [{"id": "CP-01"}, {"id": "CP-02"}]}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(len(result["units_changed"]), 1)
        self.assertIn("checkpoint CP-02 added", result["units_changed"][0]["changes"])

    def test_selector_changed(self):
        a = {"reasoning_units": [{"unit_id": "u1", "section_selectors": [{"by": "role", "values": ["orders"]}]}]}
        b = {"reasoning_units": [{"unit_id": "u1", "section_selectors": [{"by": "role", "values": ["orders", "notes"]}]}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(len(result["units_changed"]), 1)
        self.assertIn("section_selectors changed", result["units_changed"][0]["changes"])

    def test_task_template_changed(self):
        a = {"reasoning_units": [{"unit_id": "u1", "task_template": "old", "policy_notes": "same"}]}
        b = {"reasoning_units": [{"unit_id": "u1", "task_template": "new", "policy_notes": "same"}]}
        result = diff_reasoning_schemas(a, b)
        self.assertEqual(len(result["units_changed"]), 1)
        self.assertIn("task_template changed", result["units_changed"][0]["changes"])
        self.assertNotIn("policy_notes changed", result["units_changed"][0]["changes"])

    def test_empty_schemas(self):
        result = diff_reasoning_schemas({}, {})
        self.assertEqual(result["units_added"], [])
        self.assertEqual(result["units_removed"], [])
        self.assertEqual(result["units_changed"], [])


if __name__ == "__main__":
    unittest.main()
