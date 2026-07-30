from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch


class TestGeneralTaskWorkflowDetail(unittest.TestCase):
    @patch("app.services.general_task_service.list_general_run_events", return_value=[])
    @patch("app.services.general_task_service.fetch_one")
    def test_get_general_task_parses_workflow_trace(self, mock_fetch_one, _mock_events):
        from app.services.general_task_service import get_general_task

        mock_fetch_one.return_value = {
            "run_id": "run-1",
            "skill_id": "workflow-skill",
            "user_id": "user-1",
            "status": "success",
            "engine_profile": "general_flexible",
            "runtime_mode": "workflow",
            "execution_protocol": "code_block_v1",
            "output": "final output",
            "error_text": None,
            "error_stage": None,
            "output_artifacts_json": json.dumps([]),
            "warnings_json": json.dumps([]),
            "agent_trace_json": None,
            "workflow_trace_json": json.dumps([
                {
                    "node_id": "skill_1",
                    "skill_name": "Child Skill",
                    "status": "success",
                    "duration_ms": 120,
                }
            ]),
            "started_at": "2026-03-30T00:00:00Z",
            "ended_at": "2026-03-30T00:00:01Z",
            "duration_ms": 1000,
            "created_at": "2026-03-30T00:00:00Z",
        }

        result = get_general_task(MagicMock(), "run-1")

        self.assertEqual(result["runtime_mode"], "workflow")
        self.assertEqual(result["workflow_trace"][0]["skill_name"], "Child Skill")
        self.assertEqual(result["workflow_trace"][0]["duration_ms"], 120)


class TestExecuteWorkflow(unittest.TestCase):
    @patch("app.services.workflow_service.assert_child_skill_access")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.general_task_service.fetch_one")
    def test_failed_child_run_id_is_recorded_in_trace(
        self,
        mock_fetch_one,
        mock_run_skill_sync,
        _mock_assert_child_skill_access,
    ):
        from app.services.general_task_service import _execute_workflow

        workflow_def = {
            "format": "workflow_v1",
            "nodes": [
                {"id": "start_1", "type": "start"},
                {"id": "skill_1", "type": "skill", "data": {"skill_id": "child-skill", "skill_name": "Child Skill"}},
                {"id": "end_1", "type": "end"},
            ],
            "edges": [
                {"source": "start_1", "target": "skill_1"},
                {"source": "skill_1", "target": "end_1"},
            ],
            "frozen_versions": {
                "skill_1": {"skill_id": "child-skill", "skill_version_id": "child-v1"},
            },
        }

        mock_fetch_one.return_value = {"skill_version_id": "child-v1", "runtime_mode": "default"}
        exc = RuntimeError("child failed")
        exc.run_id = "child-run-1"
        mock_run_skill_sync.side_effect = exc

        result = _execute_workflow(
            MagicMock(),
            workflow_def=workflow_def,
            input_text="hello",
            user_id="user-1",
            is_admin=False,
            parent_run_id="parent-run-1",
            lifecycle_enforcement="allow_non_active",
            run_purpose="eval",
        )

        self.assertEqual(result["status"], "failed")
        skill_step = next(step for step in result["workflow_trace"] if step["node_id"] == "skill_1")
        self.assertEqual(skill_step["child_run_id"], "child-run-1")
        self.assertEqual(skill_step["status"], "failed")

    @patch("app.services.workflow_service.assert_child_skill_access")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.general_task_service.fetch_one")
    def test_failed_child_can_be_caught_by_condition_branch(
        self,
        mock_fetch_one,
        mock_run_skill_sync,
        _mock_assert_child_skill_access,
    ):
        from app.services.general_task_service import _execute_workflow

        workflow_def = {
            "format": "workflow_v1",
            "nodes": [
                {"id": "start_1", "type": "start"},
                {"id": "skill_1", "type": "skill", "data": {"skill_id": "child-skill", "skill_name": "Child Skill"}},
                {"id": "condition_1", "type": "condition", "data": {"condition_type": "is_success"}},
                {"id": "end_yes", "type": "end"},
                {"id": "end_no", "type": "end"},
            ],
            "edges": [
                {"source": "start_1", "target": "skill_1"},
                {"source": "skill_1", "target": "condition_1"},
                {"source": "condition_1", "target": "end_yes", "sourceHandle": "yes"},
                {"source": "condition_1", "target": "end_no", "sourceHandle": "no"},
            ],
            "frozen_versions": {
                "skill_1": {"skill_id": "child-skill", "skill_version_id": "child-v1"},
            },
        }

        mock_fetch_one.return_value = {"skill_version_id": "child-v1", "runtime_mode": "default"}
        exc = RuntimeError("child failed")
        exc.run_id = "child-run-2"
        mock_run_skill_sync.side_effect = exc

        result = _execute_workflow(
            MagicMock(),
            workflow_def=workflow_def,
            input_text="hello",
            user_id="user-1",
            is_admin=False,
            parent_run_id="parent-run-2",
            lifecycle_enforcement="allow_non_active",
            run_purpose="eval",
        )

        self.assertEqual(result["status"], "success")
        condition_step = next(step for step in result["workflow_trace"] if step["node_id"] == "condition_1")
        self.assertEqual(condition_step["output"], "no")

    @patch("app.services.workflow_service.assert_child_skill_access")
    @patch("app.services.general_task_service._evaluate_workflow_condition", return_value="maybe")
    def test_condition_without_matching_branch_raises(
        self,
        _mock_evaluate_workflow_condition,
        _mock_assert_child_skill_access,
    ):
        from app.services.general_task_service import _execute_workflow

        workflow_def = {
            "format": "workflow_v1",
            "nodes": [
                {"id": "start_1", "type": "start"},
                {"id": "condition_1", "type": "condition", "data": {"condition_type": "is_success"}},
                {"id": "end_yes", "type": "end"},
                {"id": "end_no", "type": "end"},
            ],
            "edges": [
                {"source": "start_1", "target": "condition_1"},
                {"source": "condition_1", "target": "end_yes", "sourceHandle": "yes"},
                {"source": "condition_1", "target": "end_no", "sourceHandle": "no"},
            ],
            "frozen_versions": {},
        }

        with self.assertRaisesRegex(ValueError, "workflow condition branch has no matching edge"):
            _execute_workflow(
                MagicMock(),
                workflow_def=workflow_def,
                input_text="hello",
                user_id="user-1",
                is_admin=False,
                parent_run_id="parent-run-3",
                lifecycle_enforcement="allow_non_active",
                run_purpose="eval",
            )

    @patch("app.services.workflow_service.assert_child_skill_access")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.general_task_service.fetch_one")
    def test_template_input_resolves_named_vars_and_json_fields(
        self,
        mock_fetch_one,
        mock_run_skill_sync,
        _mock_assert_child_skill_access,
    ):
        from app.services.general_task_service import _execute_workflow

        workflow_def = {
            "format": "workflow_v1",
            "nodes": [
                {"id": "start_1", "type": "start"},
                {
                    "id": "skill_1",
                    "type": "skill",
                    "data": {
                        "skill_id": "extractor",
                        "skill_name": "Extractor",
                        "output_key": "summary_json",
                    },
                },
                {
                    "id": "skill_2",
                    "type": "skill",
                    "data": {
                        "skill_id": "formatter",
                        "skill_name": "Formatter",
                        "input_mode": "template",
                        "input_template": "患者={{vars.summary_json.json.patient.name}}\n状态={{steps.skill_1.status}}\n原文={{steps.skill_1.output}}",
                    },
                },
                {"id": "end_1", "type": "end"},
            ],
            "edges": [
                {"source": "start_1", "target": "skill_1"},
                {"source": "skill_1", "target": "skill_2"},
                {"source": "skill_2", "target": "end_1"},
            ],
            "frozen_versions": {
                "skill_1": {"skill_id": "extractor", "skill_version_id": "extractor-v1"},
                "skill_2": {"skill_id": "formatter", "skill_version_id": "formatter-v1"},
            },
        }

        # Dispatch on SQL rather than call order: each successful child step also
        # reads back its own general_runs row (grounding inheritance), so a
        # positional side_effect list would desynchronize. Returning None for that
        # read means "no child grounding", i.e. today's result payload.
        versions = {
            "extractor-v1": {"skill_version_id": "extractor-v1", "runtime_mode": "default"},
            "formatter-v1": {"skill_version_id": "formatter-v1", "runtime_mode": "default"},
        }

        def _fetch_one(_conn, sql, params=None):
            if "FROM skill_versions" in sql:
                return versions[params[0]]
            if "FROM general_runs" in sql:
                return None
            raise AssertionError(f"unexpected query: {sql}")

        mock_fetch_one.side_effect = _fetch_one

        def run_skill_side_effect(*args, **kwargs):
            if kwargs["skill_id"] == "extractor":
                return {
                    "status": "success",
                    "output": json.dumps({"patient": {"name": "张三"}}),
                    "run_id": "child-run-extractor",
                    "artifacts": [],
                }
            return {
                "status": "success",
                "output": kwargs["input_text"],
                "run_id": "child-run-formatter",
                "artifacts": [],
            }

        mock_run_skill_sync.side_effect = run_skill_side_effect

        result = _execute_workflow(
            MagicMock(),
            workflow_def=workflow_def,
            input_text="hello",
            user_id="user-1",
            is_admin=False,
            parent_run_id="parent-run-vars",
            lifecycle_enforcement="allow_non_active",
            run_purpose="eval",
        )

        formatter_input = mock_run_skill_sync.call_args_list[1].kwargs["input_text"]
        self.assertEqual(mock_run_skill_sync.call_args_list[1].kwargs["lifecycle_enforcement"], "allow_non_active")
        self.assertEqual(mock_run_skill_sync.call_args_list[1].kwargs["run_purpose"], "eval")
        self.assertIn("患者=张三", formatter_input)
        self.assertIn("状态=success", formatter_input)
        self.assertIn('"patient": {"name": "\\u5f20\\u4e09"}', formatter_input)
        formatter_step = next(step for step in result["workflow_trace"] if step["node_id"] == "skill_2")
        self.assertEqual(formatter_step["status"], "success")
        self.assertEqual(formatter_step["output_key"], None)


class TestWorkflowChildGroundingInheritance(unittest.TestCase):
    """A workflow parent inherits grounding only from its own success children.

    The parent has no knowledge access of its own: the child run already minted
    receipts, validated citations and persisted the frozen display projection into
    its own `trace_json.knowledge_grounding`. So `_execute_workflow` reads that row
    back by `(run_id, parent_run_id)` and inherits only a valid persisted payload.
    """

    PARENT_RUN_ID = "parent-grounding-run"
    PUBLIC_KEYS = {"status", "scope", "sources"}

    @staticmethod
    def _source(**overrides) -> dict:
        entry = {
            "source_ref": "src1-aaa",
            "source_kind": "kb",
            "document_id": "doc-1",
            "document_name": "妊娠期用药指南",
            "chunk_id": "chunk-1",
            "page_no": 12,
            "locator_kind": "chunk",
            "excerpt": "妊娠期禁用该药。",
            "usage": "citation",
            "runtime_owner": "general_prompt",
            "origin_run_id": None,
        }
        entry.update(overrides)
        return entry

    @classmethod
    def _grounding(cls, *, status="used", scope="skill_kb", sources=None) -> dict:
        return {
            "status": status,
            "scope": scope,
            "sources": list(sources) if sources is not None else [cls._source()],
        }

    @classmethod
    def _child_row(cls, *, status="success", grounding=None, parent_run_id=None) -> dict:
        payload = {"trace_version": "phase1_v2", "run_type": "general"}
        if grounding is not None:
            payload["knowledge_grounding"] = grounding
        return {
            "status": status,
            "parent_run_id": parent_run_id or cls.PARENT_RUN_ID,
            "trace_json": json.dumps(payload, ensure_ascii=False),
        }

    @classmethod
    def _workflow_def(cls, node_count: int) -> dict:
        node_ids = [f"skill_{index + 1}" for index in range(node_count)]
        nodes = [{"id": "start_1", "type": "start"}]
        nodes.extend(
            {
                "id": node_id,
                "type": "skill",
                "data": {"skill_id": f"child-{node_id}", "skill_name": f"Child {node_id}"},
            }
            for node_id in node_ids
        )
        nodes.append({"id": "end_1", "type": "end"})
        chain = ["start_1", *node_ids, "end_1"]
        return {
            "format": "workflow_v1",
            "nodes": nodes,
            "edges": [
                {"source": source, "target": target}
                for source, target in zip(chain, chain[1:])
            ],
            "frozen_versions": {
                node_id: {"skill_id": f"child-{node_id}", "skill_version_id": f"{node_id}-v1"}
                for node_id in node_ids
            },
        }

    def _wire(self, mock_fetch_one, mock_run_skill_sync, child_rows: dict[str, dict]):
        """Dispatch fetch_one on SQL: skill_versions read, then the child grounding read.

        The `general_runs` stub mimics the real WHERE clause: a row whose
        `parent_run_id` is not this parent is simply not found.
        """
        queries: list[tuple[str, tuple]] = []

        def _fetch_one(_conn, sql, params=None):
            if "FROM skill_versions" in sql:
                return {"skill_version_id": params[0], "runtime_mode": "default"}
            if "FROM general_runs" in sql:
                queries.append((sql, params))
                run_id, parent_run_id = params
                row = child_rows.get(run_id)
                if row is None or row.get("parent_run_id") != parent_run_id:
                    return None
                return row
            raise AssertionError(f"unexpected query: {sql}")

        mock_fetch_one.side_effect = _fetch_one

        calls: list[int] = []

        def _run_skill_sync(*_args, **_kwargs):
            calls.append(1)
            # The in-flight result always claims success; only the DB row decides.
            return {
                "status": "success",
                "output": f"child output {len(calls)}",
                "run_id": f"child-run-{len(calls)}",
                "artifacts": [],
            }

        mock_run_skill_sync.side_effect = _run_skill_sync
        return queries

    def _run(self, node_count: int):
        from app.services.general_task_service import _execute_workflow

        return _execute_workflow(
            MagicMock(),
            workflow_def=self._workflow_def(node_count),
            input_text="hello",
            user_id="user-1",
            is_admin=False,
            parent_run_id=self.PARENT_RUN_ID,
            lifecycle_enforcement="allow_non_active",
            run_purpose="eval",
        )

    @patch("app.services.workflow_service.assert_child_skill_access")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.general_task_service.fetch_one")
    def test_used_sources_are_inherited_with_origin_forced_to_child_and_deduped(
        self,
        mock_fetch_one,
        mock_run_skill_sync,
        _mock_assert_child_skill_access,
    ):
        queries = self._wire(mock_fetch_one, mock_run_skill_sync, {
            "child-run-1": self._child_row(grounding=self._grounding(sources=[
                # A forged origin must not survive; the same served source cited
                # twice by one child stays one entry.
                self._source(origin_run_id="somebody-elses-run"),
                self._source(origin_run_id="somebody-elses-run"),
            ])),
            "child-run-2": self._child_row(grounding=self._grounding(sources=[
                self._source(source_ref="src1-bbb", document_id="doc-2",
                            document_name="抗菌药物指导原则", chunk_id="chunk-9",
                            page_no=None),
            ])),
        })

        result = self._run(2)

        self.assertEqual(result["status"], "success")
        grounding = result["knowledge_grounding"]
        self.assertEqual(set(grounding.keys()), self.PUBLIC_KEYS)
        self.assertEqual(grounding["status"], "used")
        self.assertEqual(grounding["scope"], "skill_kb")
        self.assertEqual(
            [(item["source_ref"], item["origin_run_id"]) for item in grounding["sources"]],
            [("src1-aaa", "child-run-1"), ("src1-bbb", "child-run-2")],
        )
        first, second = grounding["sources"]
        self.assertEqual(first["document_id"], "doc-1")
        self.assertEqual(first["chunk_id"], "chunk-1")
        self.assertEqual(first["page_no"], 12)
        self.assertEqual(second["document_name"], "抗菌药物指导原则")
        self.assertIsNone(second["page_no"])
        # Each read is bound to the child run id *and* this parent.
        self.assertEqual([params for _sql, params in queries],
                         [("child-run-1", self.PARENT_RUN_ID), ("child-run-2", self.PARENT_RUN_ID)])
        for sql, _params in queries:
            self.assertIn("run_id = %s", sql)
            self.assertIn("parent_run_id = %s", sql)

    @patch("app.services.workflow_service.assert_child_skill_access")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.general_task_service.fetch_one")
    def test_child_result_success_but_persisted_status_failed_or_cancelled_inherits_nothing(
        self,
        mock_fetch_one,
        mock_run_skill_sync,
        _mock_assert_child_skill_access,
    ):
        for db_status in ("failed", "cancelled", "running"):
            with self.subTest(db_status=db_status):
                queries = self._wire(mock_fetch_one, mock_run_skill_sync, {
                    "child-run-1": self._child_row(
                        status=db_status, grounding=self._grounding(),
                    ),
                })

                result = self._run(1)

                self.assertEqual(result["status"], "success")
                self.assertNotIn("knowledge_grounding", result)
                self.assertEqual(len(queries), 1)

    @patch("app.services.workflow_service.assert_child_skill_access")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.general_task_service.fetch_one")
    def test_row_owned_by_another_parent_is_not_found_and_inherits_nothing(
        self,
        mock_fetch_one,
        mock_run_skill_sync,
        _mock_assert_child_skill_access,
    ):
        queries = self._wire(mock_fetch_one, mock_run_skill_sync, {
            "child-run-1": self._child_row(
                grounding=self._grounding(), parent_run_id="some-other-parent",
            ),
        })

        result = self._run(1)

        self.assertEqual(result["status"], "success")
        self.assertNotIn("knowledge_grounding", result)
        self.assertEqual(queries[0][1], ("child-run-1", self.PARENT_RUN_ID))

    @patch("app.services.workflow_service.assert_child_skill_access")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.general_task_service.fetch_one")
    def test_sourceless_children_aggregate_to_error_and_bad_payloads_are_dropped(
        self,
        mock_fetch_one,
        mock_run_skill_sync,
        _mock_assert_child_skill_access,
    ):
        self._wire(mock_fetch_one, mock_run_skill_sync, {
            "child-run-1": self._child_row(
                grounding=self._grounding(status="unavailable", sources=[]),
            ),
            "child-run-2": self._child_row(
                grounding=self._grounding(status="error", sources=[]),
            ),
            # Fails the frozen validator (used with no source) -> contributes
            # nothing at all, not even its status.
            "child-run-3": self._child_row(grounding=self._grounding(sources=[])),
        })

        result = self._run(3)

        grounding = result["knowledge_grounding"]
        self.assertEqual(set(grounding.keys()), self.PUBLIC_KEYS)
        self.assertEqual(grounding["status"], "error")
        self.assertEqual(grounding["sources"], [])
        self.assertEqual(grounding["scope"], "skill_kb")


class TestWorkflowDefinitionValidation(unittest.TestCase):
    @patch("app.services.workflow_service._get_latest_published_child")
    def test_validate_workflow_definition_rejects_unknown_named_variable(
        self,
        mock_get_latest_published_child,
    ):
        from app.services.workflow_service import validate_workflow_definition

        mock_get_latest_published_child.return_value = {
            "skill_id": "child-skill",
            "skill_version_id": "child-v1",
            "status": "published",
            "runtime_mode": "default",
            "visibility_scope": "user",
        }

        workflow_def = {
            "format": "workflow_v1",
            "nodes": [
                {"id": "start_1", "type": "start"},
                {
                    "id": "skill_1",
                    "type": "skill",
                    "data": {"skill_id": "child-skill", "skill_name": "Child"},
                },
                {
                    "id": "skill_2",
                    "type": "skill",
                    "data": {
                        "skill_id": "child-skill",
                        "skill_name": "Child 2",
                        "input_mode": "template",
                        "input_template": "{{vars.summary_json}}",
                    },
                },
                {"id": "end_1", "type": "end"},
            ],
            "edges": [
                {"source": "start_1", "target": "skill_1"},
                {"source": "skill_1", "target": "skill_2"},
                {"source": "skill_2", "target": "end_1"},
            ],
        }

        result, messages, _normalized = validate_workflow_definition(
            MagicMock(),
            parent_skill={"visibility_scope": "user"},
            workflow_definition=workflow_def,
        )

        self.assertEqual(result, "error")
        self.assertTrue(any("summary_json" in message for message in messages))


class TestWorkflowTemplateRendering(unittest.TestCase):
    @patch("app.services.general_task_service.logger")
    def test_unknown_template_expression_logs_warning(self, mock_logger):
        from app.services.general_task_service import _render_workflow_template

        rendered = _render_workflow_template(
            "{{vars.summary_json.extra}}",
            prev_output="",
            step_results={},
            output_key_to_node_id={},
        )

        self.assertEqual(rendered, "")
        mock_logger.warning.assert_called_once()
        self.assertIn("vars.summary_json.extra", mock_logger.warning.call_args.args[1])


class TestPublishWorkflowVersion(unittest.TestCase):
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.fetch_one")
    @patch("app.services.workflow_service.freeze_workflow_definition")
    @patch("app.services.workflow_service.validate_workflow_definition")
    def test_publish_version_validates_and_freezes_workflow(
        self,
        mock_validate_workflow_definition,
        mock_freeze_workflow_definition,
        mock_fetch_one,
        mock_execute,
    ):
        from app.services.skill_service import publish_version

        mock_fetch_one.side_effect = [
            {
                "validation_result": "pass",
                "clinical_intent": "workflow skill",
                "rule_templates_json": "[]",
                "input_schema_json": "{}",
                "runtime_mode": "workflow",
                "agent_policy_json": None,
                "origin_listing_id": None,
                "compiled_dsl_json": json.dumps({
                    "format": "workflow_v1",
                    "nodes": [],
                    "edges": [],
                }),
            },
            {
                "skill_id": "workflow-skill",
                "execution_profile": "general_flexible",
                "visibility_scope": "user",
                "owner_user_id": "user-1",
                "updated_by": "user-1",
            },
            {"cnt": 0},
        ]
        mock_validate_workflow_definition.return_value = (
            "pass",
            [],
            {"format": "workflow_v1", "nodes": [], "edges": []},
        )
        mock_freeze_workflow_definition.return_value = {
            "format": "workflow_v1",
            "nodes": [],
            "edges": [],
            "frozen_versions": {},
        }

        warnings = publish_version(MagicMock(), "workflow-skill", "version-1", "release", user_id="author-1")

        self.assertEqual(len(warnings), 1)
        self.assertIn("知识库文档", warnings[0])
        mock_validate_workflow_definition.assert_called_once()
        mock_freeze_workflow_definition.assert_called_once()
        compiled_updates = [
            call.args[2][0]
            for call in mock_execute.call_args_list
            if "compiled_dsl_json" in call.args[1]
        ]
        self.assertEqual(len(compiled_updates), 2)
        self.assertIn('"frozen_versions": {}', compiled_updates[-1])


if __name__ == "__main__":
    unittest.main()
