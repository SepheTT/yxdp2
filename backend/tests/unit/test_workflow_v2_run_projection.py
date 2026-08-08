"""How a published ``general_workflow_v2`` version reaches the run page.

Three real failures are pinned here, all found on a flow that ran correctly on
the host but could not be operated from the browser:

1. every generated step was persisted at ``{x: 0, y: 0}``, so the canvas drew
   three nodes on one point;
2. the Version row carried an empty input/output schema and run-config carried
   no workflow format, so the run page projected a flow as a plain Skill and
   never rendered the field its start step requires;
3. the run API carries form values as strings while the V2 start step refuses
   implicit conversion, so a number or yes/no field could not be run at all.

The graph stays the only editable owner throughout: every schema below is a
projection of the stored definition, never a second thing to keep in sync.
"""

from __future__ import annotations

import asyncio
import json
import unittest
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

from app.services.general_workflow_v2_service import (
    coerce_workflow_v2_start_inputs,
    project_workflow_v2_io_schema,
    workflow_v2_output_fields,
    workflow_v2_start_fields,
)
from app.services.skill_run_service import get_run_config_v2, stream_skill_run, validate_inputs

V2 = "general_workflow_v2"
_USER = "user-1"


def _definition(start_fields: list[dict], output_fields: list[dict] | None = None) -> dict:
    return {
        "format": V2,
        "schema_version": 1,
        "nodes": [
            {
                "id": "start_1", "type": "start_input", "node_version": 1, "label": "开始",
                "position": {"x": 120, "y": 120},
                "config": {"fields": start_fields},
                "error_policy": {"mode": "stop", "max_attempts": 1},
            },
            {
                "id": "out_3", "type": "output", "node_version": 1, "label": "输出",
                "position": {"x": 440, "y": 120},
                "config": {"fields": output_fields if output_fields is not None else [{
                    "key": "answer", "label": "回答", "primary": True, "nullable": False,
                    "value_ref": {"scope": "node", "node_id": "start_1", "output_key": "question", "path": []},
                }]},
                "error_policy": {"mode": "stop", "max_attempts": 1},
            },
        ],
        "edges": [],
        "frozen_dependencies": None,
    }


_QUESTION_ONLY = _definition([
    {"key": "question", "label": "用户问题", "type": "text", "required": True, "description": "要回答的问题"},
])


# -- 1. the host lays generated steps out ----------------------------------
class TestGeneratedStepsGetRealPositions(unittest.TestCase):
    def _tools(self):
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        return WorkflowV2GraphTools({})

    def test_three_generated_steps_do_not_share_one_point(self) -> None:
        tools = self._tools()
        tools.execute("add_workflow_node", {
            "type": "start_input", "client_ref": "s", "label": "开始",
            "config": {"fields": [{"key": "question", "label": "问题", "type": "text", "required": True}]},
        })
        tools.execute("add_workflow_node", {
            "type": "llm", "client_ref": "gen", "label": "生成",
            "config": {
                "prompt_template": "回答 {{q}}",
                "inputs": {"q": {"scope": "node", "node_id": "s", "output_key": "question", "path": []}},
                "output": {"mode": "text", "json_schema": None},
                "generation": {"temperature": 0.2, "max_tokens": 1024},
            },
        })
        tools.execute("add_workflow_node", {
            "type": "output", "client_ref": "o", "label": "输出",
            "config": {"fields": [{
                "key": "answer", "label": "回答", "primary": True, "nullable": False,
                "value_ref": {"scope": "node", "node_id": "gen", "output_key": "text", "path": []},
            }]},
        })

        positions = [(node["position"]["x"], node["position"]["y"]) for node in tools.definition["nodes"]]
        self.assertEqual(len(positions), 3)
        self.assertEqual(len(set(positions)), 3, "a generated flow must not stack every step on one point")
        for x, y in positions:
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 0)
            self.assertLess(x, 4000, "a legal flow stays inside one viewport")
            self.assertLess(y, 4000)

    def test_a_full_twelve_step_flow_still_has_no_two_steps_at_one_point(self) -> None:
        tools = self._tools()
        for index in range(12):
            tools.execute("add_workflow_node", {
                "type": "template_transform", "client_ref": f"t{index}", "label": f"步骤{index}",
                "config": {"template": "固定文本", "inputs": {}},
            })
        positions = [(node["position"]["x"], node["position"]["y"]) for node in tools.definition["nodes"]]
        self.assertEqual(len(set(positions)), 12)

    def test_iteration_body_steps_are_laid_out_too(self) -> None:
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        tools = WorkflowV2GraphTools({})
        tools.execute("add_workflow_node", {
            "type": "start_input", "client_ref": "s", "label": "开始",
            "config": {"fields": [{"key": "items", "label": "文件", "type": "list<file>", "required": True}]},
        })
        tools.execute("add_workflow_node", {
            "type": "iteration", "client_ref": "loop", "label": "逐条处理",
            "config": {
                "items_ref": {"scope": "node", "node_id": "s", "output_key": "items", "path": []},
                "max_concurrency": 2,
                "body": {
                    "nodes": [
                        {"type": "template_transform", "client_ref": "b1", "label": "一",
                         "config": {"template": "甲", "inputs": {}}},
                        {"type": "template_transform", "client_ref": "b2", "label": "二",
                         "config": {"template": "乙", "inputs": {}}},
                    ],
                    "edges": [],
                    "output_ref": {"scope": "node", "node_id": "b2", "output_key": "text", "path": []},
                },
            },
        })
        body = tools.definition["nodes"][1]["config"]["body"]["nodes"]
        positions = [(node["position"]["x"], node["position"]["y"]) for node in body]
        self.assertEqual(len(set(positions)), 2, "body steps must be readable too")


# -- 2. the graph projects the run form ------------------------------------
class TestRunFormIsProjectedFromTheGraph(unittest.TestCase):
    def test_the_start_step_owns_the_form(self) -> None:
        fields = workflow_v2_start_fields(_definition([
            {"key": "question", "label": "用户问题", "type": "text", "required": True, "description": "要回答的问题"},
            {"key": "mode", "label": "模式", "type": "enum", "required": False, "options": ["快", "准"]},
            {"key": "", "label": "无键", "type": "text", "required": False},
            {"key": "weird", "label": "未知类型", "type": "matrix", "required": False},
        ]))
        self.assertEqual([item["key"] for item in fields], ["question", "mode"])
        self.assertEqual(fields[0]["label"], "用户问题")
        self.assertTrue(fields[0]["required"])
        self.assertEqual(fields[0]["description"], "要回答的问题")
        self.assertEqual(fields[1]["options"], ["快", "准"])

    def test_the_output_step_owns_the_result_and_leaks_no_wiring(self) -> None:
        fields = workflow_v2_output_fields(_QUESTION_ONLY)
        self.assertEqual(fields, [{"key": "answer", "label": "回答", "primary": True, "nullable": False}])
        self.assertNotIn("value_ref", json.dumps(fields))

    def test_a_definition_without_exactly_one_start_projects_nothing(self) -> None:
        broken = _definition([{"key": "q", "label": "问题", "type": "text", "required": True}])
        broken["nodes"].append(dict(broken["nodes"][0], id="start_2"))
        self.assertEqual(workflow_v2_start_fields(broken), [])
        self.assertEqual(workflow_v2_start_fields({}), [])
        self.assertEqual(workflow_v2_start_fields(None), [])

    def test_apply_writes_the_projected_schema_onto_the_version(self) -> None:
        from app.services.general_authoring_service import _v2_version_payload

        draft = {"description": "问答", "draft_id": "d1", "request_id": "r1"}
        payload = _v2_version_payload(draft, label="authoring-draft-v1", frozen=_QUESTION_ONLY)
        self.assertEqual(payload["input_schema"], {
            "source": "workflow_v2_start",
            "fields": [{
                "key": "question", "label": "用户问题", "type": "text",
                "required": True, "description": "要回答的问题",
            }],
        })
        self.assertEqual(payload["output_schema"]["fields"][0]["key"], "answer")
        self.assertEqual(payload["workflow_definition"], _QUESTION_ONLY)


# -- 3. run-config projects the format, never the browser ------------------
class TestRunConfigProjectsTheWorkflowFormat(unittest.TestCase):
    skill = {
        "skill_id": "sk-flow", "skill_name": "问答流程", "skill_code": "flow",
        "skill_category": "general", "skill_scope": "general", "capability_type": "directory_query",
        "execution_profile": "general_flexible", "status": "published", "visibility_scope": "system",
        "owner_user_id": "owner-1", "updated_by": "owner-1",
    }

    def _config(self, version: dict) -> dict:
        with patch("app.services.skill_run_service.fetch_all", return_value=[]), patch(
            "app.services.skill_run_service.fetch_one", side_effect=[self.skill, version, version],
        ):
            result = get_run_config_v2(MagicMock(), "sk-flow", user_id=_USER, is_admin=False)
        assert result is not None
        return result

    def test_a_published_v2_version_projects_its_format_and_its_form(self) -> None:
        result = self._config({
            "skill_version_id": "v-1", "version_label": "authoring-draft-v1", "is_published": 1,
            "runtime_mode": "workflow",
            # Exactly what the reported failure stored: an empty row schema.
            "input_schema_json": '{"source":"workflow_editor","fields":[]}',
            "output_schema_json": '{"source":"workflow_editor","fields":[]}',
            "compiled_dsl_json": json.dumps(_QUESTION_ONLY),
        })
        self.assertEqual(result["workflow_format"], V2)
        self.assertEqual(result["runtime_mode"], "workflow")
        self.assertEqual([item["key"] for item in result["input_schema"]["fields"]], ["question"])
        self.assertEqual(result["input_schema"]["fields"][0]["label"], "用户问题")
        self.assertEqual(result["output_schema_json"]["fields"][0]["label"], "回答")

    def test_a_v1_workflow_keeps_its_own_editor_schema(self) -> None:
        result = self._config({
            "skill_version_id": "v-1", "version_label": "v1", "is_published": 1,
            "runtime_mode": "workflow",
            "input_schema_json": '{"source":"workflow_editor","fields":[{"key":"topic","required":true}]}',
            "output_schema_json": '{"source":"workflow_editor","fields":[]}',
            "compiled_dsl_json": json.dumps({"format": "general_workflow_v1", "steps": []}),
        })
        self.assertEqual(result["workflow_format"], "general_workflow_v1")
        self.assertEqual(result["input_schema"]["fields"][0]["key"], "topic")

    def test_the_run_entry_reports_the_rollback_state_before_the_user_presses_run(self) -> None:
        # M6 flag acceptance found this: with the flag off the runtime refuses a
        # published V2 (`general_workflow_v2 is disabled`), but run-config still
        # answered can_run=true, so the page offered 运行 and the user learned
        # about the rollback from a failed run.
        version = {
            "skill_version_id": "v-1", "version_label": "m6-wf-v1", "is_published": 1,
            "runtime_mode": "workflow",
            "input_schema_json": "{}", "output_schema_json": "{}",
            "compiled_dsl_json": json.dumps(_QUESTION_ONLY),
        }
        with patch("app.services.general_workflow_v2_service.workflow_v2_enabled", return_value=False):
            blocked = self._config(version)
        self.assertFalse(blocked["can_run"])
        self.assertEqual(blocked["block_reason"], "workflow_v2_disabled")
        self.assertTrue(blocked["block_message"])
        # Readable history is the other half of the rollback contract.
        self.assertEqual(blocked["workflow_format"], V2)
        self.assertEqual(blocked["selected_version_label"], "m6-wf-v1")
        self.assertEqual([item["key"] for item in blocked["input_schema"]["fields"]], ["question"])

        with patch("app.services.general_workflow_v2_service.workflow_v2_enabled", return_value=True):
            live = self._config(version)
        self.assertTrue(live["can_run"])
        self.assertIsNone(live["block_reason"])

    def test_the_flag_never_blocks_a_non_v2_version(self) -> None:
        version = {
            "skill_version_id": "v-1", "version_label": "v2", "is_published": 1,
            "runtime_mode": "default",
            "input_schema_json": '{"source":"prompt_editor","fields":[]}',
            "output_schema_json": "{}",
        }
        with patch("app.services.general_workflow_v2_service.workflow_v2_enabled", return_value=False):
            result = self._config(version)
        self.assertTrue(result["can_run"])
        self.assertIsNone(result["block_reason"])

    def test_an_ordinary_skill_has_no_workflow_format_at_all(self) -> None:
        result = self._config({
            "skill_version_id": "v-1", "version_label": "v2", "is_published": 1,
            "runtime_mode": "default",
            "input_schema_json": '{"source":"prompt_editor","fields":[{"key":"q","required":true}]}',
            "output_schema_json": "{}",
            # Even a stray V2 blob on a non-workflow version proves nothing.
            "compiled_dsl_json": json.dumps(_QUESTION_ONLY),
        })
        self.assertIsNone(result["workflow_format"])
        self.assertEqual(result["input_schema"]["source"], "prompt_editor")

    def test_the_graph_not_the_row_decides_whether_a_run_is_complete(self) -> None:
        # The editor autosaves the definition, not the row's schema, so a row
        # that still demands a removed field must not block a legal run.
        version = {
            "runtime_mode": "workflow",
            "input_schema_json": '{"source":"workflow_v2_start","fields":[{"key":"gone","required":true}]}',
            "compiled_dsl_json": json.dumps(_QUESTION_ONLY),
        }
        self.assertEqual(validate_inputs(version, {"question": "为什么"}), [])
        self.assertEqual(validate_inputs(version, {}), ["question"])


# -- 4. typed inputs reach the strict runtime ------------------------------
class TestStartInputsAreCoercedAtTheBoundary(unittest.TestCase):
    definition = _definition([
        {"key": "question", "label": "问题", "type": "text", "required": True},
        {"key": "count", "label": "数量", "type": "number", "required": False},
        {"key": "detailed", "label": "详细", "type": "boolean", "required": False},
        {"key": "mode", "label": "模式", "type": "enum", "required": False, "options": ["快"]},
        {"key": "extras", "label": "材料", "type": "list<file>", "required": False},
    ])

    def test_form_strings_become_the_types_the_start_step_declared(self) -> None:
        coerced = coerce_workflow_v2_start_inputs(self.definition, {
            "question": "为什么", "count": "12", "detailed": "True", "mode": "快",
            "extras": '["file_a", "file_b"]',
        })
        self.assertEqual(coerced["question"], "为什么")
        self.assertEqual(coerced["count"], 12)
        self.assertIs(coerced["detailed"], True)
        self.assertEqual(coerced["mode"], "快")
        self.assertEqual(coerced["extras"], ["file_a", "file_b"])
        self.assertEqual(coerce_workflow_v2_start_inputs(self.definition, {"count": "1.5"})["count"], 1.5)
        self.assertEqual(coerce_workflow_v2_start_inputs(self.definition, {"extras": "file_a"})["extras"], ["file_a"])

    def test_an_unconvertible_value_is_passed_through_so_the_runtime_still_refuses_it(self) -> None:
        coerced = coerce_workflow_v2_start_inputs(self.definition, {
            "count": "十二", "detailed": "也许", "extras": "[oops",
        })
        self.assertEqual(coerced["count"], "十二")
        self.assertEqual(coerced["detailed"], "也许")
        self.assertEqual(coerced["extras"], "[oops")

    def test_a_key_the_start_step_never_declared_is_left_exactly_as_sent(self) -> None:
        coerced = coerce_workflow_v2_start_inputs(self.definition, {"forged": "12"})
        self.assertEqual(coerced["forged"], "12")

    def test_the_runtime_accepts_what_the_boundary_produced(self) -> None:
        from app.services.general_workflow_v2_executors import exec_start_input

        coerced = coerce_workflow_v2_start_inputs(self.definition, {"question": "为什么", "count": "12"})
        ctx = MagicMock()
        ctx.workflow_inputs = coerced
        ctx.input_text = ""
        ctx.runtime_file_ids = []
        result = exec_start_input(ctx, self.definition["nodes"][0], MagicMock())
        self.assertEqual(result.outputs["count"].value, 12)
        self.assertEqual(result.outputs["question"].value, "为什么")

    @patch("app.services.skill_run_service._update_run_failed")
    @patch("app.services.skill_run_service._update_run_success")
    @patch("app.services.skill_run_service.get_conn")
    @patch("app.services.skill_run_service.execute")
    @patch("app.services.skill_run_service.uuid.uuid4", return_value="run-flow-1")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.general_task_service._build_file_role_context", return_value={})
    def test_the_run_entry_hands_the_runtime_typed_workflow_inputs(
        self,
        _file_role_context,
        mock_run_skill_sync,
        _uuid,
        _execute,
        mock_get_conn,
        _update_success,
        _update_failed,
    ) -> None:
        mock_run_skill_sync.return_value = {"output": "ok"}
        mock_get_conn.return_value = nullcontext(MagicMock())
        version = {
            "skill_version_id": "v-1",
            "runtime_mode": "workflow",
            "compiled_dsl_json": json.dumps(self.definition),
        }

        async def _collect():
            _run_id, stream = await stream_skill_run(
                MagicMock(),
                {"skill_id": "sk-flow", "skill_name": "问答流程"},
                version,
                user_id=_USER,
                is_admin=False,
                inputs={"question": "为什么", "count": "12", "detailed": "true"},
                source="skill_runs",
            )
            async for _chunk in stream:
                pass

        asyncio.run(_collect())

        options = mock_run_skill_sync.call_args.kwargs["options_override"]
        self.assertEqual(options["_workflow_inputs"], {
            "question": "为什么", "count": 12, "detailed": True,
        })

    @patch("app.services.skill_run_service._update_run_failed")
    @patch("app.services.skill_run_service._update_run_success")
    @patch("app.services.skill_run_service.get_conn")
    @patch("app.services.skill_run_service.execute")
    @patch("app.services.skill_run_service.uuid.uuid4", return_value="run-v1-1")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.general_task_service._build_file_role_context", return_value={})
    def test_a_v1_workflow_run_is_unchanged(
        self,
        _file_role_context,
        mock_run_skill_sync,
        _uuid,
        _execute,
        mock_get_conn,
        _update_success,
        _update_failed,
    ) -> None:
        mock_run_skill_sync.return_value = {"output": "ok"}
        mock_get_conn.return_value = nullcontext(MagicMock())
        version = {
            "skill_version_id": "v-1",
            "runtime_mode": "workflow",
            "compiled_dsl_json": json.dumps({"format": "general_workflow_v1", "steps": []}),
        }

        async def _collect():
            _run_id, stream = await stream_skill_run(
                MagicMock(),
                {"skill_id": "sk-v1", "skill_name": "旧流程"},
                version,
                user_id=_USER,
                is_admin=False,
                inputs={"count": "12"},
                source="skill_runs",
            )
            async for _chunk in stream:
                pass

        asyncio.run(_collect())

        options = mock_run_skill_sync.call_args.kwargs["options_override"]
        self.assertEqual(options["_workflow_inputs"], {"count": "12"})


if __name__ == "__main__":
    unittest.main()
