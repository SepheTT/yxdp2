from __future__ import annotations

from copy import deepcopy
import unittest
import uuid

from app.services.agent_authoring_governance_service import apply_skill_identity_command
from app.services.agent_authoring_revision_service import canonical_candidate_snapshot
from app.services.agent_runtime_contracts import canonical_sha256, validate_contract


def _candidate() -> dict:
    return {
        "object_type": "skill",
        "display_name": "制度问答",
        "description": "根据制度资料回答问题",
        "skill_spec": {
            "runtime_mode": "default",
            "input_schema": {
                "fields": [{
                    "key": "question", "label": "问题", "type": "textarea", "required": True,
                }],
            },
            "output_schema": {
                "fields": [],
                "model_config": {"temperature": 0.2, "max_tokens": 2048},
                "result_contract": {"kind": "text", "description": "回答"},
            },
            "prompt_template": "回答 {{question}}",
            "external_operations": [
                {"connection_id": "his_readonly", "operation_id": "get_patient"},
                {"connection_id": "lis_readonly", "operation_id": "get_labs"},
            ],
        },
        "environment_requirements": [],
    }


class AgentAuthoringRevisionContractTests(unittest.TestCase):
    def test_snapshot_is_full_five_field_truth_and_round_trips_without_loss(self) -> None:
        snapshot = canonical_candidate_snapshot(_candidate())
        self.assertEqual(
            set(snapshot),
            {"object_type", "display_name", "description", "skill_spec", "environment_requirements"},
        )
        self.assertNotIn("schema_version", snapshot)
        self.assertNotIn("workflow_spec", snapshot)
        self.assertEqual(
            snapshot["skill_spec"]["external_operations"],
            _candidate()["skill_spec"]["external_operations"],
        )
        self.assertEqual(snapshot["skill_spec"]["input_schema"]["source"], "prompt_editor")
        self.assertEqual(snapshot["skill_spec"]["output_schema"]["source"], "prompt_editor")
        self.assertEqual(snapshot["skill_spec"]["output_schema"]["result_contract"]["required_keys"], [])
        self.assertEqual(
            canonical_candidate_snapshot(snapshot, from_canonical_truth=True),
            snapshot,
        )

    def test_array_order_is_preserved_and_changes_the_canonical_hash(self) -> None:
        first = canonical_candidate_snapshot(_candidate())
        reordered_input = _candidate()
        reordered_input["skill_spec"]["external_operations"].reverse()
        second = canonical_candidate_snapshot(reordered_input)
        self.assertEqual(
            second["skill_spec"]["external_operations"],
            reordered_input["skill_spec"]["external_operations"],
        )
        self.assertNotEqual(canonical_sha256(first), canonical_sha256(second))

    def test_shared_legacy_normalizer_is_unchanged_but_new_wire_schema_is_strict(self) -> None:
        legacy = {"display_name": "old", "description": "old"}
        apply_skill_identity_command(
            legacy,
            {"display_name": 123, "description": "  evidence constrained  "},
        )
        self.assertEqual(legacy, {"display_name": "123", "description": "evidence constrained"})

        valid = {
            "draft_id": str(uuid.uuid4()),
            "base_revision": {"revision": 0, "content_hash": "a" * 64},
            "commands": [{
                "name": "set_skill_identity",
                "arguments": {"display_name": "123", "description": "evidence constrained"},
            }],
        }
        validate_contract("authoring-draft-revise-args.schema.json", valid)
        invalid = deepcopy(valid)
        invalid["commands"][0]["arguments"]["display_name"] = 123
        with self.assertRaises(ValueError):
            validate_contract("authoring-draft-revise-args.schema.json", invalid)


if __name__ == "__main__":
    unittest.main()
