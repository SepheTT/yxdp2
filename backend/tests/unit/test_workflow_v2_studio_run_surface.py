"""M5 fix round: the Studio run surface the workbench recovers from.

Owner-scoped test history, incremental (`after_seq`) event reads, the safe-resume
verdict, and the publish receipt — all read-only projections over rows M1–M4
already own.
"""

from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from app.services import general_workflow_v2_studio_projection as projection

_V2 = "app.services.general_workflow_v2_service"


def _definition() -> dict:
    return {
        "format": "general_workflow_v2",
        "schema_version": 1,
        "nodes": [
            {"id": "start", "type": "start_input", "node_version": 1, "label": "开始",
             "position": {"x": 0, "y": 0},
             "config": {"fields": [{"key": "q", "label": "问题", "type": "text", "required": True}]},
             "error_policy": {"mode": "stop", "max_attempts": 1}},
            {"id": "a", "type": "template_transform", "node_version": 1, "label": "组合",
             "position": {"x": 0, "y": 1},
             "config": {"template": "{{v}}", "inputs": {"v": {"scope": "node", "node_id": "start", "output_key": "q", "path": []}}},
             "error_policy": {"mode": "stop", "max_attempts": 1}},
            {"id": "b", "type": "template_transform", "node_version": 1, "label": "再组合",
             "position": {"x": 0, "y": 2},
             "config": {"template": "{{v}}", "inputs": {"v": {"scope": "node", "node_id": "a", "output_key": "text", "path": []}}},
             "error_policy": {"mode": "stop", "max_attempts": 1}},
        ],
        "edges": [
            {"id": "e1", "source": "start", "source_port": "default", "target": "a", "target_port": "control"},
            {"id": "e2", "source": "a", "source_port": "default", "target": "b", "target_port": "control"},
        ],
        "frozen_dependencies": {"schema_version": 1, "skills": {}, "knowledge_scopes": {}, "model_routes": {}, "external_operations": {}},
    }


def _run_row(**overrides) -> dict:
    row = {
        "run_id": "r1",
        "user_id": "u1",
        "status": "success",
        "run_purpose": "studio_eval",
        "started_at": "2026-08-08T00:00:00Z",
        "ended_at": "2026-08-08T00:00:10Z",
        "created_at": "2026-08-08T00:00:00Z",
        "duration_ms": 10_000,
        "error_text": None,
        "skill_version_snapshot_json": json.dumps({"workflow_v2_proof": {
            "test_scope": "full_workflow",
            "target_node_id": None,
            "requested_external_write_test_mode": "sample",
        }}),
    }
    row.update(overrides)
    return row


class TestRunHistoryTests(unittest.TestCase):
    def test_history_is_owner_scoped_and_names_the_running_one(self) -> None:
        rows = [
            _run_row(run_id="r2", status="running", ended_at=None),
            _run_row(run_id="r1"),
            _run_row(run_id="other", user_id="u2"),
        ]
        with patch('app.services.skill_run_router_service.fetch_all', return_value=rows), \
                patch('app.services.skill_run_router_service.check_object_read_access', return_value=None):
            result = projection.list_workflow_v2_test_runs(
                MagicMock(), skill_id="s1", version_id="v1", user_id="u1", is_admin=False,
            )
        self.assertEqual([item["run_id"] for item in result["items"]], ["r2", "r1"],
                         "another owner's run is not listed")
        self.assertEqual(result["current_run_id"], "r2")
        self.assertEqual(result["latest_run_id"], "r2")
        self.assertEqual(result["items"][0]["test_scope"], "full_workflow")
        self.assertEqual(result["items"][0]["external_write_test_mode"], "sample")

    def test_an_admin_sees_every_run_for_the_version(self) -> None:
        rows = [_run_row(run_id="other", user_id="u2")]
        with patch('app.services.skill_run_router_service.fetch_all', return_value=rows), \
                patch('app.services.skill_run_router_service.check_object_read_access', return_value=None):
            result = projection.list_workflow_v2_test_runs(
                MagicMock(), skill_id="s1", version_id="v1", user_id="u1", is_admin=True,
            )
        self.assertEqual([item["run_id"] for item in result["items"]], ["other"])

    def test_no_runs_means_nothing_to_recover(self) -> None:
        with patch('app.services.skill_run_router_service.fetch_all', return_value=[]):
            result = projection.list_workflow_v2_test_runs(
                MagicMock(), skill_id="s1", version_id="v1", user_id="u1", is_admin=False,
            )
        self.assertIsNone(result["current_run_id"])
        self.assertIsNone(result["latest_run_id"])


class IncrementalEventTests(unittest.TestCase):
    def test_only_events_after_the_given_seq_are_returned(self) -> None:
        events = [
            {"seq": 4, "event_type": "workflow_node_finished", "status": "success",
             "payload": {"node_id": "a"}, "label": "", "detail": "", "event_id": "e", "run_id": "r1", "created_at": ""},
        ]
        with patch.object(projection, "fetch_one", return_value=_run_row()), \
                patch('app.services.skill_run_router_service.check_object_read_access', return_value=None), \
                patch("app.services.general_run_event_service.list_general_run_events", return_value=events) as reader:
            page = projection.read_workflow_v2_run_events(
                MagicMock(), run_id="r1", user_id="u1", is_admin=False, after_seq=3,
            )
        reader.assert_called_once()
        self.assertEqual(reader.call_args.kwargs["after_seq"], 3)
        self.assertEqual(page["last_seq"], 4)
        self.assertEqual(page["status"], "success")

    def test_an_empty_page_keeps_the_cursor_where_it_was(self) -> None:
        with patch.object(projection, "fetch_one", return_value=_run_row()), \
                patch('app.services.skill_run_router_service.check_object_read_access', return_value=None), \
                patch("app.services.general_run_event_service.list_general_run_events", return_value=[]):
            page = projection.read_workflow_v2_run_events(
                MagicMock(), run_id="r1", user_id="u1", is_admin=False, after_seq=7,
            )
        self.assertEqual(page["last_seq"], 7)

    def test_another_owner_and_a_production_run_are_invisible(self) -> None:
        for row in (_run_row(user_id="u2"), _run_row(run_purpose="production_review"), None):
            with patch.object(projection, "fetch_one", return_value=row):
                with self.assertRaises(LookupError):
                    projection.read_workflow_v2_run_events(
                        MagicMock(), run_id="r1", user_id="u1", is_admin=False, after_seq=0,
                    )


class ResumePlanTests(unittest.TestCase):
    """「修复后从这里继续」 is allowed only when reuse is provably safe."""

    def _plan(self, *, trace_nodes, hashes_match=True, definition=None, node_id="b", include_seeds=False, process_cleared=False):
        graph = definition or _definition()
        proof_hashes = {
            "execution_definition_hash": "h1",
            "dependency_manifest_hash": "h2",
            "input_schema_hash": "h3",
        }
        run_hashes = dict(proof_hashes) if hashes_match else {**proof_hashes, "execution_definition_hash": "drifted"}
        version_row = {
            "compiled_dsl_json": json.dumps(graph),
            "owner_user_id": "u1",
            "updated_by": "u1",
        }
        run_row = _run_row(
            status="failed",
            workflow_trace_json=json.dumps({"nodes": trace_nodes}),
            skill_version_snapshot_json=json.dumps({"workflow_v2_proof": {**run_hashes, "test_scope": "full_workflow"}}),
        )
        if process_cleared:
            run_row['process_cleared_at'] = '2020-01-01'
        with patch.object(projection, "fetch_one", side_effect=[version_row, run_row]), \
                patch(f"{_V2}.require_workflow_v2_enabled"), \
                patch(f"{_V2}.workflow_v2_hashes", return_value=proof_hashes):
            return projection.build_workflow_v2_resume_plan(
                MagicMock(), skill_id="s1", version_id="v1", run_id="r1",
                node_id=node_id, user_id="u1", is_admin=False,
                include_seeds=include_seeds,
            )

    def test_process_expiry_blocks_reuse_before_seed_projection(self):
        plan = self._plan(trace_nodes=self._REUSABLE_TRACE, include_seeds=True, process_cleared=True)
        self.assertFalse(plan['can_resume'])
        self.assertEqual(plan['blocking_code'], 'workflow_resume_process_expired')

    _REUSABLE_TRACE = [
        {"node_id": "start", "status": "success", "active_ports": ["default"], "resume_outputs": {"q": "问题"}},
        {"node_id": "a", "status": "success", "active_ports": ["default"], "resume_outputs": {"text": "内容"}},
        {"node_id": "b", "status": "failed", "error_code": "workflow_template_value_missing"},
    ]

    def test_a_clean_failure_with_reusable_upstream_may_continue(self) -> None:
        plan = self._plan(trace_nodes=list(self._REUSABLE_TRACE))
        self.assertTrue(plan["can_resume"])
        self.assertIsNone(plan["blocking_code"])
        self.assertEqual(plan["reused_node_ids"], ["a", "start"])

    def test_the_browser_facing_plan_carries_no_executable_values(self) -> None:
        """Which steps get reused is display; the values themselves are not.

        Handing the executable seed to the browser would make a continuation
        only as trustworthy as the round trip: any type-correct tampering would
        come back as a "reused" value. The runtime asks the same resolver for
        them directly instead.
        """

        plan = self._plan(trace_nodes=list(self._REUSABLE_TRACE))
        self.assertNotIn("seeded_outputs", plan)
        self.assertEqual(plan["reused_node_ids"], ["a", "start"])

    def test_the_runtime_may_ask_the_same_resolver_for_the_values(self) -> None:
        plan = self._plan(trace_nodes=list(self._REUSABLE_TRACE), include_seeds=True)
        self.assertEqual(plan["seeded_outputs"]["a"]["outputs"], {"text": "内容"})
        self.assertEqual(plan["seeded_outputs"]["a"]["source"], "resume")
        # Same decision, same reused interval — one owner, two readers.
        self.assertEqual(sorted(plan["seeded_outputs"]), plan["reused_node_ids"])

    def test_an_edited_draft_may_not_continue(self) -> None:
        plan = self._plan(
            trace_nodes=[
                {"node_id": "start", "status": "success", "resume_outputs": {"q": "问题"}},
                {"node_id": "a", "status": "success", "resume_outputs": {"text": "内容"}},
            ],
            hashes_match=False,
        )
        self.assertFalse(plan["can_resume"])
        self.assertEqual(plan["blocking_code"], "workflow_resume_definition_changed")

    def test_a_value_that_was_not_kept_blocks_the_continue(self) -> None:
        plan = self._plan(trace_nodes=[
            {"node_id": "start", "status": "success", "resume_outputs": {"q": "问题"}},
            # Over the per-node size ceiling, so the host kept no snapshot.
            {"node_id": "a", "status": "success"},
        ])
        self.assertFalse(plan["can_resume"])
        self.assertEqual(plan["blocking_code"], "workflow_resume_value_unavailable")

    def test_an_upstream_step_that_never_finished_blocks_the_continue(self) -> None:
        plan = self._plan(trace_nodes=[
            {"node_id": "start", "status": "success", "resume_outputs": {"q": "问题"}},
        ])
        self.assertFalse(plan["can_resume"])
        self.assertEqual(plan["blocking_code"], "workflow_resume_upstream_missing")

    def test_an_external_write_in_the_reused_interval_blocks_the_continue(self) -> None:
        graph = _definition()
        graph["nodes"][1] = {
            "id": "a", "type": "external_action", "node_version": 1, "label": "写工单",
            "position": {"x": 0, "y": 1},
            "config": {"connection_id": "c1", "operation_id": "o1", "effect": "write", "input_mapping": {}},
            "error_policy": {"mode": "stop", "max_attempts": 1},
        }
        plan = self._plan(
            trace_nodes=[
                {"node_id": "start", "status": "success", "resume_outputs": {"q": "问题"}},
                {"node_id": "a", "status": "success", "resume_outputs": {"status": "success"}},
            ],
            definition=graph,
        )
        self.assertFalse(plan["can_resume"])
        self.assertEqual(plan["blocking_code"], "workflow_resume_write_in_interval")

    def test_a_step_that_is_no_longer_in_the_flow_blocks_the_continue(self) -> None:
        plan = self._plan(trace_nodes=[], node_id="deleted-step")
        self.assertFalse(plan["can_resume"])
        self.assertEqual(plan["blocking_code"], "workflow_resume_step_missing")


class PublishResultTests(unittest.TestCase):
    """The receipt uses the publish audit row, not version creation time."""

    def _result(self, *, audit, actor=None, matched=None):
        version_row = {
            "skill_version_id": "v1",
            "version_label": "v2.0",
            "is_published": 1,
            "release_note": "上线",
            "compiled_dsl_json": json.dumps(_definition()),
            "owner_user_id": "u1",
            "updated_by": "u1",
            "skill_name": "我的流程",
        }
        rows = [version_row, audit]
        if audit is not None:
            rows.append(actor)
        with patch.object(projection, "fetch_one", side_effect=rows), \
                patch(f"{_V2}.require_workflow_v2_enabled"), \
                patch(f"{_V2}.match_workflow_v2_proof_runs", return_value={"matched_details": matched or []}):
            return projection.build_workflow_v2_publish_result(
                MagicMock(), skill_id="s1", version_id="v1", user_id="u1", is_admin=False,
            )

    def test_publish_time_and_publisher_come_from_the_publish_audit(self) -> None:
        result = self._result(
            audit={"ts": "2026-08-08T10:00:00Z", "attempted_by": "u9"},
            actor={"display_name": "张三", "username": "zhang"},
            matched=[{"run_id": "r1", "ended_at": "2026-08-08T09:00:00Z", "external_write_test_mode": "sample"}],
        )
        self.assertEqual(result["published_at"], "2026-08-08T10:00:00Z")
        self.assertEqual(result["published_by"], "张三")
        self.assertEqual(result["published_by_user_id"], "u9")
        self.assertEqual(result["test_record"]["run_id"], "r1")
        self.assertEqual(result["test_record"]["external_write_test_mode"], "sample")
        self.assertEqual(result["release_note"], "上线")
        self.assertTrue(result["dependencies_frozen"])

    def test_an_unprovable_fact_is_null_rather_than_guessed(self) -> None:
        result = self._result(audit=None)
        self.assertIsNone(result["published_at"])
        self.assertIsNone(result["published_by"])
        self.assertIsNone(result["test_record"], "no matching run means no test record, not a guess")

    def test_a_real_write_beats_a_sample_across_several_matched_runs(self) -> None:
        result = self._result(
            audit={"ts": "2026-08-08T10:00:00Z", "attempted_by": None},
            matched=[
                {"run_id": "r2", "ended_at": None, "external_write_test_mode": "sample"},
                {"run_id": "r1", "ended_at": None, "external_write_test_mode": "real"},
            ],
        )
        self.assertEqual(result["test_record"]["external_write_test_mode"], "real")
        self.assertEqual(result["test_record"]["run_count"], 2)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
