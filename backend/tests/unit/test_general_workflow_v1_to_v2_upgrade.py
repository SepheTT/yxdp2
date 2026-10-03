"""Explicit V1 → V2 upgrade.

The frozen rule: a new *unpublished* V2 Version, the V1 Version untouched, no
test proof carried over, and a named refusal wherever the two formats do not
mean the same thing.
"""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from app.services.general_workflow_v1_to_v2_upgrade import (
    UPGRADE_BRANCHING,
    UPGRADE_MULTI_SOURCE_OUTPUT,
    UPGRADE_NOT_V1,
    UPGRADE_REF_UNMAPPABLE,
    WorkflowUpgradeRefused,
    upgrade_general_workflow_v1_to_v2,
)


def _v1(nodes, edges) -> dict:
    return {"format": "general_workflow_v1", "schema_version": 1, "nodes": nodes, "edges": edges}


def _linear() -> dict:
    return _v1(
        [
            {
                "id": "start",
                "type": "start_input",
                "position": {"x": 0, "y": 0},
                "data": {
                    "label": "开始",
                    "fields": [{"key": "question", "label": "问题", "type": "text", "required": True}],
                },
            },
            {
                "id": "kb",
                "type": "knowledge_retrieval",
                "data": {
                    "label": "查资料",
                    "query_ref": {"node_id": "start", "path": "$.question"},
                    "doc_ids": ["doc-1", "doc-2"],
                },
            },
            {
                "id": "gen",
                "type": "llm",
                "data": {
                    "label": "写结论",
                    "prompt_template": "根据 {{ctx}} 回答",
                    "input_refs": {"ctx": {"node_id": "kb", "path": "$.text"}},
                },
            },
            {
                "id": "out",
                "type": "output",
                "data": {
                    "label": "输出",
                    "fields": [{
                        "key": "answer",
                        "label": "回答",
                        "primary": True,
                        "required": True,
                        "sources": [{"node_id": "gen", "path": "$.text"}],
                    }],
                },
            },
        ],
        [
            {"id": "e1", "source": "start", "target": "kb"},
            {"id": "e2", "source": "kb", "target": "gen"},
            {"id": "e3", "source": "gen", "target": "out"},
        ],
    )


class MappingTests(unittest.TestCase):
    def test_a_linear_graph_maps_node_for_node(self) -> None:
        result = upgrade_general_workflow_v1_to_v2(_linear())
        self.assertEqual(result["format"], "general_workflow_v2")
        self.assertEqual(result["schema_version"], 1)
        self.assertIsNone(result["frozen_dependencies"], "an upgrade produces a draft, not a frozen version")
        self.assertEqual([node["id"] for node in result["nodes"]], ["start", "kb", "gen", "out"])
        for node in result["nodes"]:
            self.assertEqual(node["node_version"], 1)
            self.assertEqual(node["error_policy"], {"mode": "stop", "max_attempts": 1})

    def test_value_refs_become_v2_refs(self) -> None:
        result = upgrade_general_workflow_v1_to_v2(_linear())
        by_id = {node["id"]: node for node in result["nodes"]}
        self.assertEqual(
            by_id["kb"]["config"]["query_ref"],
            {"scope": "node", "node_id": "start", "output_key": "question", "path": []},
        )
        self.assertEqual(
            by_id["gen"]["config"]["inputs"]["ctx"],
            {"scope": "node", "node_id": "kb", "output_key": "text", "path": []},
        )

    def test_a_nested_path_keeps_its_remaining_segments(self) -> None:
        graph = _linear()
        graph["nodes"][2]["data"]["input_refs"]["ctx"] = {"node_id": "kb", "path": "$.hits.first"}
        result = upgrade_general_workflow_v1_to_v2(graph)
        by_id = {node["id"]: node for node in result["nodes"]}
        self.assertEqual(
            by_id["gen"]["config"]["inputs"]["ctx"],
            {"scope": "node", "node_id": "kb", "output_key": "hits", "path": ["first"]},
        )

    def test_pinned_documents_become_scope_refs(self) -> None:
        result = upgrade_general_workflow_v1_to_v2(_linear())
        by_id = {node["id"]: node for node in result["nodes"]}
        self.assertEqual(
            by_id["kb"]["config"]["scope_refs"],
            [{"kind": "document", "id": "doc-1"}, {"kind": "document", "id": "doc-2"}],
        )

    def test_required_becomes_nullable_inverted(self) -> None:
        result = upgrade_general_workflow_v1_to_v2(_linear())
        by_id = {node["id"]: node for node in result["nodes"]}
        field = by_id["out"]["config"]["fields"][0]
        self.assertTrue(field["primary"])
        self.assertFalse(field["nullable"], "a V1 required field is a V2 non-nullable field")

    def test_edges_get_the_v2_port_contract(self) -> None:
        result = upgrade_general_workflow_v1_to_v2(_linear())
        for edge in result["edges"]:
            self.assertEqual(edge["source_port"], "default")
            self.assertEqual(edge["target_port"], "control")


class RefusalTests(unittest.TestCase):
    """Anything that cannot be translated faithfully is refused, not guessed."""

    def _refusal(self, graph) -> str:
        with self.assertRaises(WorkflowUpgradeRefused) as caught:
            upgrade_general_workflow_v1_to_v2(graph)
        return caught.exception.code

    def test_a_v2_or_unknown_definition_is_refused(self) -> None:
        self.assertEqual(self._refusal({"format": "general_workflow_v2"}), UPGRADE_NOT_V1)
        self.assertEqual(self._refusal(None), UPGRADE_NOT_V1)

    def test_a_branching_graph_is_refused_rather_than_reshaped(self) -> None:
        graph = _linear()
        graph["nodes"].append({
            "id": "cond",
            "type": "condition",
            "data": {"label": "判断", "left": {"node_id": "kb", "path": "$.text"}, "operator": "exists"},
        })
        self.assertEqual(self._refusal(graph), UPGRADE_BRANCHING)

    def test_a_multi_source_output_field_is_refused(self) -> None:
        graph = _linear()
        graph["nodes"][3]["data"]["fields"][0]["sources"] = [
            {"node_id": "gen", "path": "$.text"},
            {"node_id": "kb", "path": "$.text"},
        ]
        self.assertEqual(self._refusal(graph), UPGRADE_MULTI_SOURCE_OUTPUT)

    def test_a_whole_node_reference_is_refused(self) -> None:
        graph = _linear()
        graph["nodes"][2]["data"]["input_refs"]["ctx"] = {"node_id": "kb", "path": "$"}
        self.assertEqual(self._refusal(graph), UPGRADE_REF_UNMAPPABLE)

    def test_refusal_messages_are_business_language(self) -> None:
        graph = _linear()
        graph["nodes"].append({"id": "cond", "type": "condition", "data": {"label": "判断"}})
        with self.assertRaises(WorkflowUpgradeRefused) as caught:
            upgrade_general_workflow_v1_to_v2(graph)
        message = caught.exception.message
        for banned in ("node_id", "value_ref", "schema", "general_workflow_v2"):
            self.assertNotIn(banned, message)


class LifecycleTests(unittest.TestCase):
    """The source Version is read-only and the new one is unpublished."""

    def test_the_new_version_is_created_through_the_existing_owner(self) -> None:
        from app.services import general_workflow_v2_studio_projection as projection

        row = {
            "skill_version_id": "v1",
            "version_label": "v1",
            "clinical_intent": "旧版流程",
            "compiled_dsl_json": json.dumps(_linear()),
            "is_published": 1,
            "owner_user_id": "u1",
            "updated_by": "u1",
        }
        created: list[dict] = []

        def _create(conn, skill_id, payload, **kwargs):
            created.append({"skill_id": skill_id, "payload": payload})
            return "new-version"

        conn = unittest.mock.MagicMock()
        with patch.object(projection, "fetch_one", return_value=row), \
                patch("app.services.general_workflow_v2_service.require_workflow_v2_enabled"), \
                patch("app.services.skill_service.create_skill_version", _create):
            result = projection.upgrade_workflow_v1_version_to_v2(
                conn, skill_id="s1", source_version_id="v1", user_id="u1", is_admin=False,
            )

        self.assertEqual(result["version_id"], "new-version")
        self.assertFalse(result["is_published"])
        self.assertFalse(result["has_test_proof"], "an upgraded draft inherits no test proof")
        self.assertEqual(len(created), 1)
        payload = created[0]["payload"]
        self.assertEqual(payload["runtime_mode"], "workflow")
        # The Version owner's own contract for a workflow version. Sending
        # `compiled_dsl` instead made every real call fail its required-field
        # check while this mocked test stayed green.
        self.assertEqual(payload["workflow_definition"]["format"], "general_workflow_v2")
        self.assertNotIn("compiled_dsl", payload)
        # Nothing was written back onto the source version.
        for call in conn.mock_calls:
            self.assertNotIn("UPDATE skill_versions", str(call))

    def test_the_payload_satisfies_the_real_version_owner_contract(self) -> None:
        """No mock over ``create_skill_version``'s own payload validation.

        The previous build only ever exercised a stub, so the upgrade shipped
        with a payload the real owner rejects outright. This drives the real
        function far enough to clear its required-field and runtime_mode checks
        and to reach the real V2 compiler, then stops at the first write.
        """

        from app.services import general_workflow_v2_studio_projection as projection
        from app.services import skill_service

        row = {
            "skill_version_id": "v1",
            "version_label": "v1",
            "clinical_intent": "旧版流程",
            "compiled_dsl_json": json.dumps(_linear()),
            "is_published": 1,
            "owner_user_id": "u1",
            "updated_by": "u1",
        }
        skill_row = {
            "skill_id": "s1",
            "execution_profile": "general_flexible",
            "skill_scope": "general",
            "capability_type": "general",
            "applicable_review_type": None,
            "owner_user_id": "u1",
            "updated_by": "u1",
            "visibility_scope": "user",
        }
        compiled: list[dict] = []

        def _compile(conn, *, parent_skill, workflow_definition, user_id, is_admin, freeze_dependencies):
            compiled.append(workflow_definition)
            return "pass", [], dict(workflow_definition)

        class _Stop(RuntimeError):
            """The first persistence attempt; the payload contract already held."""

        def _skill_fetch_one(conn, sql, params=None):
            return skill_row if "FROM skills" in str(sql) else None

        conn = unittest.mock.MagicMock()
        # Plan 3.2/4: the real version owner now rechecks live selection.
        from dataclasses import replace
        from app.core.config import get_settings
        live_settings = replace(get_settings(), feature_general_engine=True, feature_general_workflow_v2=True)
        with patch('app.services.runtime_capability_catalog_service.get_settings', return_value=live_settings), \
                patch('app.services.runtime_capability_catalog_service.fetch_one', return_value={
                    'role': 'member', 'is_active': True, 'access_profile': 'standard'}), \
                patch('app.services.general_workflow_v2_studio_projection.read_workflow_v2_resource_definitions', return_value={
                    'documents': [{'id': doc, 'display_name': '参考资料', 'ready': True} for doc in ('doc-1', 'doc-2')],
                    'collections': [], 'capabilities': []}), \
                patch.object(projection, "fetch_one", return_value=row), \
                patch("app.services.general_workflow_v2_service.require_workflow_v2_enabled"), \
                patch.object(skill_service, "fetch_one", side_effect=_skill_fetch_one), \
                patch.object(skill_service, "execute", side_effect=_Stop()), \
                patch(
                    "app.services.general_workflow_v2_service.compile_workflow_v2_for_version",
                    _compile,
                ):
            with self.assertRaises(_Stop):
                projection.upgrade_workflow_v1_version_to_v2(
                    conn, skill_id="s1", source_version_id="v1", user_id="u1", is_admin=False,
                )

        self.assertEqual(len(compiled), 1, "the real V2 compiler was reached")
        self.assertEqual(compiled[0]["format"], "general_workflow_v2")
        self.assertIsNone(
            compiled[0].get("frozen_dependencies"),
            "an upgrade produces a draft, so it carries no frozen manifest and no test proof",
        )

    def test_a_non_owner_is_refused(self) -> None:
        from app.services import general_workflow_v2_studio_projection as projection

        row = {"skill_version_id": "v1", "compiled_dsl_json": json.dumps(_linear()), "owner_user_id": "someone-else"}
        with patch.object(projection, "fetch_one", return_value=row), \
                patch("app.services.general_workflow_v2_service.require_workflow_v2_enabled"):
            with self.assertRaises(PermissionError):
                projection.upgrade_workflow_v1_version_to_v2(
                    unittest.mock.MagicMock(),
                    skill_id="s1",
                    source_version_id="v1",
                    user_id="u1",
                    is_admin=False,
                )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
