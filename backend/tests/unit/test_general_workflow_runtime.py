from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from app.core.database import dumps_json


def _branch_graph() -> dict:
    return {
        "format": "general_workflow_v1",
        "nodes": [
            {"id": "start", "type": "start_input", "data": {"fields": [{"key": "question", "type": "text", "required": True}]}},
            {"id": "classify", "type": "llm", "data": {"prompt_template": "判断 {{question}}", "input_refs": {"question": {"node_id": "start", "path": "$.question"}}}},
            {"id": "branch", "type": "condition", "data": {"left": {"node_id": "classify", "path": "$.text"}, "operator": "contains", "right": "高"}},
            {"id": "yes", "type": "llm", "data": {"prompt_template": "高风险 {{value}}", "input_refs": {"value": {"node_id": "classify", "path": "$.text"}}}},
            {"id": "no", "type": "llm", "data": {"prompt_template": "普通 {{value}}", "input_refs": {"value": {"node_id": "classify", "path": "$.text"}}}},
            {"id": "output", "type": "output", "data": {"fields": [{"key": "answer", "sources": [{"node_id": "yes", "path": "$.text"}, {"node_id": "no", "path": "$.text"}], "required": True, "primary": True}]}},
        ],
        "edges": [
            {"id": "e1", "source": "start", "target": "classify"},
            {"id": "e2", "source": "classify", "target": "branch"},
            {"id": "e3", "source": "branch", "target": "yes", "sourceHandle": "yes"},
            {"id": "e4", "source": "branch", "target": "no", "sourceHandle": "no"},
            {"id": "e5", "source": "yes", "target": "output"},
            {"id": "e6", "source": "no", "target": "output"},
        ],
        "frozen_versions": {},
    }


def _execute(graph: dict, *, workflow_inputs=None, files=None):
    from app.services.general_workflow_runtime import execute_general_workflow

    return execute_general_workflow(
        MagicMock(),
        parent_skill_id="parent",
        workflow_definition=graph,
        input_text="fallback",
        workflow_inputs=workflow_inputs,
        user_id="u1",
        is_admin=False,
        parent_run_id="parent-run",
        safe_mode=False,
        runtime_file_ids=files or [],
        model_override=None,
        temperature_override=None,
        lifecycle_enforcement="allow_non_active",
        run_purpose="studio_eval",
    )


def _retrieval_graph(*, adopt: bool) -> dict:
    llm_ref = {"node_id": "retrieve", "path": "$.text"} if adopt else {"node_id": "start", "path": "$.question"}
    return {
        "format": "general_workflow_v1",
        "nodes": [
            {"id": "start", "type": "start_input", "data": {"fields": [{"key": "question", "type": "text", "required": True}]}},
            {"id": "retrieve", "type": "knowledge_retrieval", "data": {"query_ref": {"node_id": "start", "path": "$.question"}, "doc_ids": ["doc-1"]}},
            {"id": "answer", "type": "llm", "data": {"prompt_template": "回答 {{context}}", "input_refs": {"context": llm_ref}}},
            {"id": "output", "type": "output", "data": {"fields": [{"key": "answer", "sources": [{"node_id": "answer", "path": "$.text"}], "required": True, "primary": True}]}},
        ],
        "edges": [
            {"id": "e1", "source": "start", "target": "retrieve"},
            {"id": "e2", "source": "retrieve", "target": "answer"},
            {"id": "e3", "source": "answer", "target": "output"},
        ],
        "frozen_versions": {},
    }


def _child_graph() -> dict:
    return {
        "format": "general_workflow_v1",
        "nodes": [
            {"id": "start", "type": "start_input", "data": {"fields": [{"key": "question", "type": "text", "required": True}]}},
            {"id": "child", "type": "skill", "data": {"skill_id": "child-1", "input_mapping": {"input": {"node_id": "start", "path": "$.question"}}}},
            {"id": "output", "type": "output", "data": {"fields": [{"key": "answer", "sources": [{"node_id": "child", "path": "$.text"}], "required": True, "primary": True}]}},
        ],
        "edges": [
            {"id": "e1", "source": "start", "target": "child"},
            {"id": "e2", "source": "child", "target": "output"},
        ],
        "frozen_versions": {"child": {"skill_id": "child-1", "skill_version_id": "child-v1"}},
    }


class TestGeneralWorkflowRuntime(unittest.TestCase):
    @patch("app.services.general_workflow_runtime.time.monotonic", side_effect=[0.0, 601.0])
    def test_workflow_timeout_is_enforced_before_a_node_starts(self, _clock):
        with self.assertRaisesRegex(ValueError, "workflow_timeout"):
            _execute(_branch_graph(), workflow_inputs={"question": "x"})

    @patch("app.services.general_workflow_runtime.fetch_one", return_value={"status": "running"})
    @patch("app.services.general_task_service._call_llm_raw", side_effect=["高风险", "需要复核"])
    def test_only_yes_branch_executes_and_output_trace_is_complete(self, llm, _status):
        result = _execute(_branch_graph(), workflow_inputs={"question": "这个风险高吗"})
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["output"], "需要复核")
        self.assertEqual(llm.call_count, 2)
        trace_ids = [item["node_id"] for item in result["workflow_trace"]]
        self.assertEqual(trace_ids, ["start", "classify", "branch", "yes", "output"])
        self.assertNotIn("no", trace_ids)
        branch = next(item for item in result["workflow_trace"] if item["node_id"] == "branch")
        self.assertEqual(branch["branch"], "yes")

    @patch("app.services.general_workflow_runtime.fetch_one", return_value={"status": "running"})
    @patch("app.services.general_task_service._call_llm_raw", side_effect=["普通", "直接通过"])
    def test_only_no_branch_executes(self, llm, _status):
        result = _execute(_branch_graph(), workflow_inputs={"question": "普通问题"})
        self.assertEqual(result["output"], "直接通过")
        trace_ids = [item["node_id"] for item in result["workflow_trace"]]
        self.assertIn("no", trace_ids)
        self.assertNotIn("yes", trace_ids)
        self.assertEqual(llm.call_count, 2)

    def test_start_input_types_and_file_membership_are_host_validated(self):
        from app.services.general_workflow_runtime import _coerce_start_inputs

        fields = [
            {"key": "count", "type": "number", "required": True},
            {"key": "enabled", "type": "boolean", "required": True},
            {"key": "attachment", "type": "file", "required": True},
        ]
        values = _coerce_start_inputs(
            fields,
            input_text="",
            workflow_inputs={"count": "3", "enabled": "是", "attachment": "file-1"},
            runtime_file_ids=["file-1"],
        )
        self.assertEqual(values, {"count": 3, "enabled": True, "attachment": "file-1"})
        with self.assertRaisesRegex(ValueError, "workflow_input_file_not_resolved"):
            _coerce_start_inputs(
                fields,
                input_text="",
                workflow_inputs={"count": "3", "enabled": "true", "attachment": "/tmp/file"},
                runtime_file_ids=["file-1"],
            )

    @patch("app.services.general_workflow_runtime._remint_child_grounding", return_value=set())
    @patch("app.services.general_task_service.run_skill_sync", return_value={"run_id": "child-run", "output": "child output"})
    @patch("app.services.general_workflow_service._accessible_frozen_child")
    @patch("app.services.general_workflow_runtime.fetch_one", return_value={"status": "running"})
    def test_frozen_child_runs_exact_version_without_latest_publish_retarget(
        self,
        _status,
        accessible_child,
        run_child,
        _remint,
    ):
        accessible_child.return_value = {
            "skill_id": "child-1",
            "skill_version_id": "child-v1",
            "runtime_mode": "default",
            "input_schema_json": {"fields": [{"key": "input", "required": True}]},
        }
        result = _execute(_child_graph(), workflow_inputs={"question": "hello"})
        self.assertEqual(result["output"], "child output")
        self.assertEqual(run_child.call_args.kwargs["version"]["skill_version_id"], "child-v1")
        self.assertEqual(run_child.call_args.kwargs["lifecycle_enforcement"], "allow_non_active")
        self.assertEqual(run_child.call_args.kwargs['general_input'], {'input': 'hello'})

    @patch("app.services.general_workflow_runtime.fetch_one", return_value={"status": "cancelled"})
    def test_cancelled_parent_starts_no_node(self, _status):
        with self.assertRaisesRegex(ValueError, "CANCELLED"):
            _execute(_branch_graph(), workflow_inputs={"question": "x"})

    @patch("app.services.general_workflow_runtime.fetch_one", return_value={"status": "running"})
    @patch("app.services.general_task_service._call_llm_raw", side_effect=RuntimeError("model failed"))
    def test_node_failure_carries_completed_trace(self, _llm, _status):
        try:
            _execute(_branch_graph(), workflow_inputs={"question": "x"})
        except RuntimeError as exc:
            trace = getattr(exc, "workflow_trace", None)
            self.assertIsInstance(trace, list)
            self.assertEqual(trace[-1]["node_id"], "classify")
            self.assertEqual(trace[-1]["status"], "failed")
        else:
            self.fail("expected model failure")

    @patch("app.services.general_workflow_runtime.fetch_one", return_value={"status": "running"})
    @patch("app.services.general_task_service._call_llm_raw", return_value="采用后的回答")
    @patch("app.services.general_task_service._build_skill_runtime_tools")
    def test_retrieval_source_is_displayed_only_when_final_output_adopts_it(self, build_tools, _llm, _status):
        from app.services.knowledge_source_projection_service import (
            LOCATOR_KIND_CHUNK,
            RUNTIME_OWNER_WORKFLOW,
            USAGE_CITATION,
        )

        def builder(*_args, **kwargs):
            registry = kwargs["receipt_registry"]
            receipt = registry.mint(
                document_id="doc-1",
                document_name="制度.pdf",
                usage=USAGE_CITATION,
                runtime_owner=RUNTIME_OWNER_WORKFLOW,
                locator_kind=LOCATOR_KIND_CHUNK,
                chunk_id="chunk-1",
                page_no=2,
                excerpt="制度片段",
                channel="workflow_search",
            )

            def search(_payload, **_runtime):
                return dumps_json({"results": [{"content": "制度片段", "source_ref": receipt.source_ref}]})

            return [], {"search_skill_kb": search}, []

        build_tools.side_effect = builder
        adopted = _execute(_retrieval_graph(adopt=True), workflow_inputs={"question": "规则是什么"})
        self.assertEqual(len(adopted["knowledge_grounding"]["sources"]), 1)
        self.assertEqual(adopted["knowledge_grounding"]["sources"][0]["usage"], "deterministic")

        ignored = _execute(_retrieval_graph(adopt=False), workflow_inputs={"question": "规则是什么"})
        self.assertNotIn("knowledge_grounding", ignored)


if __name__ == "__main__":
    unittest.main()
