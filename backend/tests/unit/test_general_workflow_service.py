from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


def retrieval_graph() -> dict:
    return {
        "format": "general_workflow_v1",
        "nodes": [
            {"id": "start", "type": "start_input", "data": {"fields": [{"key": "question", "label": "问题", "type": "text", "required": True}]}},
            {"id": "retrieve", "type": "knowledge_retrieval", "data": {"query_ref": {"node_id": "start", "path": "$.question"}, "doc_ids": ["doc-1"]}},
            {"id": "answer", "type": "llm", "data": {"prompt_template": "依据资料回答 {{context}}", "input_refs": {"context": {"node_id": "retrieve", "path": "$.text"}}}},
            {"id": "output", "type": "output", "data": {"fields": [{"key": "answer", "label": "回答", "sources": [{"node_id": "answer", "path": "$.text"}], "required": True, "primary": True}]}},
        ],
        "edges": [
            {"id": "e1", "source": "start", "target": "retrieve"},
            {"id": "e2", "source": "retrieve", "target": "answer"},
            {"id": "e3", "source": "answer", "target": "output"},
        ],
        "frozen_versions": {},
    }


def conditional_graph() -> dict:
    return {
        "format": "general_workflow_v1",
        "nodes": [
            {"id": "start", "type": "start_input", "data": {"fields": [{"key": "question", "label": "问题", "type": "text", "required": True}]}},
            {"id": "classify", "type": "llm", "data": {"prompt_template": "判断 {{question}}", "input_refs": {"question": {"node_id": "start", "path": "$.question"}}}},
            {"id": "branch", "type": "condition", "data": {"left": {"node_id": "classify", "path": "$.text"}, "operator": "contains", "right": "高"}},
            {"id": "yes_skill", "type": "skill", "data": {"skill_id": "child-1", "input_mapping": {"input": {"node_id": "classify", "path": "$.text"}}}},
            {"id": "no_llm", "type": "llm", "data": {"prompt_template": "直接回答 {{input}}", "input_refs": {"input": {"node_id": "classify", "path": "$.text"}}}},
            {"id": "output", "type": "output", "data": {"fields": [{"key": "answer", "label": "回答", "sources": [{"node_id": "yes_skill", "path": "$.text"}, {"node_id": "no_llm", "path": "$.text"}], "required": True, "primary": True}]}},
        ],
        "edges": [
            {"id": "e1", "source": "start", "target": "classify"},
            {"id": "e2", "source": "classify", "target": "branch"},
            {"id": "e3", "source": "branch", "target": "yes_skill", "sourceHandle": "yes"},
            {"id": "e4", "source": "branch", "target": "no_llm", "sourceHandle": "no"},
            {"id": "e5", "source": "yes_skill", "target": "output"},
            {"id": "e6", "source": "no_llm", "target": "output"},
        ],
        "frozen_versions": {},
    }


class TestGeneralWorkflowValidation(unittest.TestCase):
    def test_plan_assembly_rebases_value_refs_to_host_node_ids(self):
        from app.services.general_workflow_service import assemble_workflow_from_plan

        definition = assemble_workflow_from_plan(
            [
                {"client_ref": "start", "type": "start_input", "next_refs": ["answer"], "branches": {}},
                {"client_ref": "answer", "type": "llm", "next_refs": ["out"], "branches": {}},
                {"client_ref": "out", "type": "output", "next_refs": [], "branches": {}},
            ],
            {
                "start": {"label": "输入", "fields": []},
                "answer": {
                    "label": "回答",
                    "prompt_template": "{{question}}",
                    "input_refs": {"question": {"node_id": "start", "path": "$.question"}},
                },
                "out": {
                    "label": "输出",
                    "fields": [{"key": "answer", "sources": [{"node_id": "answer", "path": "$.text"}]}],
                },
            },
        )

        ids = {node["type"]: node["id"] for node in definition["nodes"]}
        answer = next(node for node in definition["nodes"] if node["type"] == "llm")
        output = next(node for node in definition["nodes"] if node["type"] == "output")
        self.assertEqual(answer["data"]["input_refs"]["question"]["node_id"], ids["start_input"])
        self.assertEqual(output["data"]["fields"][0]["sources"][0]["node_id"], ids["llm"])

    @patch("app.services.general_workflow_service.fetch_one")
    def test_frozen_child_remains_accessible_after_a_new_version_is_published(self, fetch):
        from app.services.general_workflow_service import _accessible_frozen_child

        fetch.return_value = {
            "skill_id": "child-1",
            "skill_version_id": "child-v1",
            "runtime_mode": "default",
            "status": "published",
            "owner_user_id": "u1",
            "visibility_scope": "user",
            "is_published": 0,
        }
        result = _accessible_frozen_child(
            MagicMock(),
            frozen={"skill_id": "child-1", "skill_version_id": "child-v1"},
            user_id="u1",
            is_admin=False,
        )
        self.assertEqual(result["skill_version_id"], "child-v1")
        self.assertNotIn("sv.is_published", fetch.call_args.args[1])

    def test_retrieval_llm_output_contract_passes(self):
        from app.services.general_workflow_service import validate_general_workflow_definition

        status, messages, normalized = validate_general_workflow_definition(
            MagicMock(),
            parent_skill={"skill_id": "parent", "owner_user_id": "u1", "visibility_scope": "user"},
            workflow_definition=retrieval_graph(),
            user_id="u1",
            is_admin=False,
            freeze_versions=False,
            planned_doc_ids={"doc-1"},
        )
        self.assertEqual((status, messages), ("pass", []))
        self.assertEqual(normalized["format"], "general_workflow_v1")

    @patch("app.services.general_workflow_service._latest_accessible_child")
    def test_condition_phi_and_child_version_are_frozen(self, child):
        from app.services.general_workflow_service import validate_general_workflow_definition

        child.return_value = {
            "skill_id": "child-1",
            "skill_version_id": "child-v7",
            "version_label": "v7",
            "input_schema_json": {"fields": [{"key": "input", "required": True}]},
        }
        status, messages, normalized = validate_general_workflow_definition(
            MagicMock(),
            parent_skill={"skill_id": "parent", "owner_user_id": "u1", "visibility_scope": "user"},
            workflow_definition=conditional_graph(),
            user_id="u1",
            is_admin=False,
            freeze_versions=True,
            planned_doc_ids=set(),
        )
        self.assertEqual((status, messages), ("pass", []))
        self.assertEqual(normalized["frozen_versions"]["yes_skill"]["skill_version_id"], "child-v7")

    def test_cycle_and_non_output_merge_fail_closed(self):
        from app.services.general_workflow_service import validate_general_workflow_definition

        graph = retrieval_graph()
        graph["edges"].append({"id": "cycle", "source": "answer", "target": "retrieve"})
        status, messages, _ = validate_general_workflow_definition(
            MagicMock(),
            parent_skill={"skill_id": "parent", "owner_user_id": "u1", "visibility_scope": "user"},
            workflow_definition=graph,
            user_id="u1",
            is_admin=False,
            freeze_versions=False,
            planned_doc_ids={"doc-1"},
        )
        self.assertEqual(status, "error")
        self.assertTrue(any("cycle" in message or "indegree" in message for message in messages))

    def test_value_ref_must_be_upstream_and_use_safe_path(self):
        from app.services.general_workflow_service import validate_general_workflow_definition

        graph = retrieval_graph()
        graph["nodes"][1]["data"]["query_ref"] = {"node_id": "answer", "path": "value.text"}
        status, messages, _ = validate_general_workflow_definition(
            MagicMock(),
            parent_skill={"skill_id": "parent", "owner_user_id": "u1", "visibility_scope": "user"},
            workflow_definition=graph,
            user_id="u1",
            is_admin=False,
            freeze_versions=False,
            planned_doc_ids={"doc-1"},
        )
        self.assertEqual(status, "error")
        self.assertTrue(any("ValueRef" in message for message in messages))

    def test_unknown_fields_and_non_scalar_condition_value_fail_closed(self):
        from app.services.general_workflow_service import validate_general_workflow_definition

        graph = retrieval_graph()
        graph["external_url"] = "https://example.invalid"
        graph["nodes"][2]["data"]["model"] = "client-selected"
        graph["edges"][0]["sourceHandle"] = "yes"
        graph["nodes"].insert(3, {
            "id": "branch",
            "type": "condition",
            "data": {
                "left": {"node_id": "answer", "path": "$.text"},
                "operator": "equals",
                "right": ["not", "a", "scalar"],
            },
        })
        graph["edges"][2] = {"id": "e3a", "source": "answer", "target": "branch"}
        graph["edges"].extend([
            {"id": "e3b", "source": "branch", "target": "output", "sourceHandle": "yes"},
            {"id": "e3c", "source": "branch", "target": "output", "sourceHandle": "no"},
        ])

        status, messages, _ = validate_general_workflow_definition(
            MagicMock(),
            parent_skill={"skill_id": "parent", "owner_user_id": "u1", "visibility_scope": "user"},
            workflow_definition=graph,
            user_id="u1",
            is_admin=False,
            freeze_versions=False,
            planned_doc_ids={"doc-1"},
        )
        self.assertEqual(status, "error")
        self.assertTrue(any("unsupported fields" in message for message in messages))
        self.assertTrue(any("branch handle outside" in message for message in messages))
        self.assertTrue(any("scalar right" in message for message in messages))

    @patch("app.services.general_workflow_service._latest_accessible_child")
    def test_output_phi_rejects_two_candidates_on_same_path(self, child):
        from app.services.general_workflow_service import validate_general_workflow_definition

        child.return_value = {
            "skill_id": "child-1",
            "skill_version_id": "child-v7",
            "version_label": "v7",
            "input_schema_json": {"fields": [{"key": "input", "required": True}]},
        }
        graph = conditional_graph()
        graph["nodes"][-1]["data"]["fields"][0]["sources"].append({"node_id": "classify", "path": "$.text"})
        status, messages, _ = validate_general_workflow_definition(
            MagicMock(),
            parent_skill={"skill_id": "parent", "owner_user_id": "u1", "visibility_scope": "user"},
            workflow_definition=graph,
            user_id="u1",
            is_admin=False,
            freeze_versions=True,
            planned_doc_ids=set(),
        )
        self.assertEqual(status, "error")
        self.assertTrue(any("exactly once" in message for message in messages))


class TestFrozenVersionPreservation(unittest.TestCase):
    """`frozen_versions == {}` is a legal frozen state, not 'never frozen'."""

    def _validate(self, definition, *, freeze_versions, child=None):
        from app.services.general_workflow_service import validate_general_workflow_definition

        return validate_general_workflow_definition(
            MagicMock(),
            parent_skill={"skill_id": "parent", "owner_user_id": "u1", "visibility_scope": "user"},
            workflow_definition=definition,
            user_id="u1",
            is_admin=False,
            freeze_versions=freeze_versions,
            planned_doc_ids={"doc-1"},
        )

    def test_publish_time_validation_keeps_a_legal_empty_frozen_map(self):
        # Apply freezes a skill-node-free graph to {}; publish re-validates with
        # freeze_versions=False and must not collapse that to None, or the
        # published Workflow can never run again.
        graph = retrieval_graph()
        graph.pop("frozen_versions")
        applied_status, _messages, applied = self._validate(graph, freeze_versions=True)
        self.assertEqual((applied_status, applied["frozen_versions"]), ("pass", {}))
        published_status, messages, published = self._validate(applied, freeze_versions=False)
        self.assertEqual((published_status, messages), ("pass", []))
        self.assertEqual(published["frozen_versions"], {})

    def test_a_never_frozen_candidate_still_projects_none(self):
        graph = retrieval_graph()
        graph.pop("frozen_versions")
        status, messages, candidate = self._validate(graph, freeze_versions=False)
        self.assertEqual((status, messages), ("pass", []))
        self.assertIsNone(candidate["frozen_versions"])

    def test_frozen_graph_rejects_a_skill_node_without_its_frozen_entry(self):
        # conditional_graph() carries frozen_versions={} but has a skill node:
        # re-resolving it to the latest published child would silently retarget
        # a frozen Workflow at publish time.
        status, messages, _normalized = self._validate(conditional_graph(), freeze_versions=False)
        self.assertEqual(status, "error")
        self.assertTrue(any("missing its frozen child version" in message for message in messages))

    @patch("app.services.general_workflow_service._accessible_frozen_child")
    def test_frozen_graph_keeps_pinned_skill_entries(self, child):
        child.return_value = {
            "skill_id": "child-1",
            "skill_version_id": "child-v7",
            "version_label": "v7",
            "input_schema_json": {"fields": [{"key": "input", "required": True}]},
        }
        graph = conditional_graph()
        graph["frozen_versions"] = {
            "yes_skill": {"skill_id": "child-1", "skill_version_id": "child-v7", "version_label": "v7"}
        }
        status, messages, published = self._validate(graph, freeze_versions=False)
        self.assertEqual((status, messages), ("pass", []))
        self.assertEqual(published["frozen_versions"], graph["frozen_versions"])

    @patch("app.services.general_workflow_runtime.fetch_one", return_value=None)
    def test_runtime_accepts_a_published_graph_with_an_empty_frozen_map(self, _fetch):
        from app.services.general_workflow_runtime import execute_general_workflow

        definition = {
            "format": "general_workflow_v1",
            "nodes": [
                {"id": "start", "type": "start_input", "data": {"fields": [{"key": "question", "label": "问题", "type": "text", "required": True}]}},
                {"id": "output", "type": "output", "data": {"fields": [{"key": "answer", "label": "回答", "sources": [{"node_id": "start", "path": "$.question"}], "required": True, "primary": True}]}},
            ],
            "edges": [{"id": "e1", "source": "start", "target": "output"}],
            "frozen_versions": {},
        }
        result = execute_general_workflow(
            MagicMock(),
            parent_skill_id="parent",
            workflow_definition=definition,
            input_text="病人可以用这个药吗",
            user_id="u1",
            is_admin=False,
            parent_run_id="run-1",
            safe_mode=False,
            runtime_file_ids=[],
            model_override=None,
            temperature_override=None,
            lifecycle_enforcement="active_published",
            run_purpose="production_review",
        )
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["output"], "病人可以用这个药吗")
        # No retrieval happened, so no source is invented.
        self.assertNotIn("knowledge_grounding", result)


if __name__ == "__main__":
    unittest.main()
