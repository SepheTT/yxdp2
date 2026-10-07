from __future__ import annotations

import unittest

from app.services.general_workflow_v2_registry import (
    BASE_TYPES,
    NODE_SPECS,
    SIDE_EFFECT_NONE,
    SIDE_EFFECT_READ,
    SIDE_EFFECT_WRITE,
    build_safe_node_catalog,
    element_type_of,
    is_declared_type,
    is_list_type,
    list_of,
    resolve_side_effect,
)

EXPECTED_TYPES = {
    "table_prepare", "table_review_result", "document_prepare", "document_merge",
    "start_input",
    "document_extract",
    "grounded_structure_extract",
    "knowledge_retrieval",
    "llm",
    "template_transform",
    "list_operator",
    "skill",
    "condition",
    "merge",
    "iteration",
    "external_action",
    "output",
}


class TestRegistryIsClosed(unittest.TestCase):
    def test_registry_declares_exactly_the_registered_frozen_types(self) -> None:
        self.assertEqual(set(NODE_SPECS), EXPECTED_TYPES)

    def test_every_entry_declares_the_full_contract(self) -> None:
        for node_type, spec in NODE_SPECS.items():
            with self.subTest(node_type=node_type):
                self.assertEqual(spec.type, node_type)
                self.assertEqual(spec.node_version, 1)
                self.assertTrue(spec.user_label)
                self.assertTrue(spec.user_description)
                self.assertTrue(spec.category)
                self.assertIn("fields", spec.config_schema)
                self.assertEqual(spec.validator, node_type)
                self.assertEqual(spec.executor, node_type)
                self.assertIn(spec.side_effect, {SIDE_EFFECT_NONE, SIDE_EFFECT_READ, SIDE_EFFECT_WRITE})
                self.assertIsInstance(spec.supports_sample_test, bool)
                self.assertIsInstance(spec.retryable_error_codes, tuple)
                self.assertIsInstance(spec.trace_projection, tuple)
                self.assertTrue(spec.trace_projection)

    def test_retryable_codes_are_a_subset_of_declared_errors(self) -> None:
        for node_type, spec in NODE_SPECS.items():
            with self.subTest(node_type=node_type):
                self.assertTrue(set(spec.retryable_error_codes) <= set(spec.error_codes))

    def test_declared_output_types_are_part_of_the_frozen_type_system(self) -> None:
        for node_type, spec in NODE_SPECS.items():
            for output in spec.output_schema:
                with self.subTest(node_type=node_type, output=output.key):
                    self.assertTrue(is_declared_type(output.type))

    def test_external_action_declares_no_private_network_errors(self) -> None:
        # The stable error vocabulary comes from the shared external operation
        # contract (M2); the node must not invent one.
        self.assertEqual(NODE_SPECS["external_action"].error_codes, ())


class TestTypeHelpers(unittest.TestCase):
    def test_list_round_trip(self) -> None:
        self.assertTrue(is_list_type(list_of("text")))
        self.assertEqual(element_type_of("list<file>"), "file")
        self.assertFalse(is_list_type("text"))

    def test_only_frozen_base_types_are_declared(self) -> None:
        self.assertEqual(
            BASE_TYPES,
            {"text", "number", "boolean", "enum", "object", "file", "artifact", "encounter"},
        )
        self.assertFalse(is_declared_type("list<list<text>>"))
        self.assertFalse(is_declared_type("json"))


class TestSideEffectResolution(unittest.TestCase):
    def test_external_action_effect_comes_from_config(self) -> None:
        read = {"type": "external_action", "config": {"effect": "read"}}
        write = {"type": "external_action", "config": {"effect": "write"}}
        missing = {"type": "external_action", "config": {}}
        self.assertEqual(resolve_side_effect(read), SIDE_EFFECT_READ)
        self.assertEqual(resolve_side_effect(write), SIDE_EFFECT_WRITE)
        # An unreadable effect must be treated as the strongest one.
        self.assertEqual(resolve_side_effect(missing), SIDE_EFFECT_WRITE)

    def test_iteration_inherits_the_strongest_body_effect(self) -> None:
        node = {
            "type": "iteration",
            "config": {
                "body": {
                    "nodes": [
                        {"type": "llm", "config": {}},
                        {"type": "external_action", "config": {"effect": "write"}},
                    ]
                }
            },
        }
        self.assertEqual(resolve_side_effect(node), SIDE_EFFECT_WRITE)

    def test_grounded_extraction_is_forbidden_inside_iteration(self) -> None:
        from app.services.general_workflow_v2_registry import ITERATION_FORBIDDEN_TYPES

        self.assertIn("grounded_structure_extract", ITERATION_FORBIDDEN_TYPES)

    def test_unknown_type_is_treated_as_a_write(self) -> None:
        self.assertEqual(resolve_side_effect({"type": "nope", "config": {}}), SIDE_EFFECT_WRITE)


class TestSafeCatalog(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = build_safe_node_catalog()

    def test_catalog_covers_every_registered_node(self) -> None:
        self.assertEqual({item["type"] for item in self.catalog["nodes"]}, EXPECTED_TYPES)
        self.assertEqual(self.catalog["format"], "general_workflow_v2")
        self.assertEqual(self.catalog["schema_version"], 1)
        self.assertEqual(self.catalog["catalog_schema_version"], 1)

    def test_catalog_never_leaks_host_internals(self) -> None:
        forbidden = {"validator", "executor"}
        for item in self.catalog["nodes"]:
            with self.subTest(node_type=item["type"]):
                self.assertEqual(set(item) & forbidden, set())

    def test_catalog_publishes_the_frozen_graph_limits(self) -> None:
        self.assertEqual(
            self.catalog["graph_limits"],
            {
                "max_nodes": 20,
                "max_edges": 40,
                "max_iteration_body_nodes": 10,
                "max_iteration_items": 50,
                "max_iteration_concurrency": 4,
                "max_node_executions": 500,
                "max_value_path_depth": 8,
                "max_run_seconds": 600,
            },
        )
        self.assertEqual(self.catalog["error_policy_modes"], ["retry_then_stop", "stop"])

    def test_llm_token_budget_catalog_preserves_minimum_and_accepts_16384(self) -> None:
        llm = next(item for item in self.catalog['nodes'] if item['type'] == 'llm')
        limits = llm['config_schema']['fields']['generation']['item_fields']['max_tokens']
        self.assertEqual(limits['minimum'], 200)
        self.assertEqual(limits['maximum'], 16384)


if __name__ == "__main__":
    unittest.main()
