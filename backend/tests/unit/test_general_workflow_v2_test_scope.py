"""M5 fix round: 只测试所选步骤 and 修复后从这里继续 really run.

The frozen contract requires two scopes beyond the full flow, and both are
host-owned: a production run can never narrow its scope, a simulated upstream
value must satisfy the same output types the graph validator derived, and
neither scope may ever support publishing.

A narrowing request that cannot be honoured *exactly* is refused, never
widened — running more than the user asked for is the one failure mode a test
of a graph with downstream writes must not have.
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from tests.support.workflow_v2_graphs import (
    definition,
    edge,
    node,
    output,
    ref,
    run,
    start,
    template,
    workflow_v2_harness,
)

from app.services.general_workflow_v2_service import (
    TEST_SCOPE_FULL_WORKFLOW,
    TEST_SCOPE_RESUME,
    TEST_SCOPE_SELECTED_STEP,
    WorkflowV2ScopeRefused,
    resolve_workflow_v2_test_scope,
)


def _chain() -> dict:
    """start → a → b → out."""

    return definition(
        [
            start(),
            template("a", "A:{{v}}", {"v": ref("start", "question")}),
            template("b", "B:{{v}}", {"v": ref("a", "text")}),
            output("out", fields=[{
                "key": "answer", "label": "回答", "value_ref": ref("b", "text"),
                "primary": True, "nullable": False,
            }]),
        ],
        [
            edge("e1", "start", "a"),
            edge("e2", "a", "b"),
            edge("e3", "b", "out"),
        ],
    )


def _options(**extra) -> dict:
    return {"workflow_v2_test_scope": TEST_SCOPE_SELECTED_STEP, **extra}


class ScopeResolutionTests(unittest.TestCase):
    def test_a_production_run_always_executes_the_whole_graph(self) -> None:
        plan = resolve_workflow_v2_test_scope(
            _chain(),
            runtime_options=_options(workflow_v2_target_node_id="a"),
            run_purpose="production_review",
        )
        self.assertEqual(plan.test_scope, TEST_SCOPE_FULL_WORKFLOW)
        self.assertEqual(plan.target_node_id, "")
        self.assertFalse(plan.stop_at_target)

    def _refusal(self, **extra) -> str:
        with self.assertRaises(WorkflowV2ScopeRefused) as caught:
            resolve_workflow_v2_test_scope(
                _chain(),
                runtime_options=_options(**extra),
                run_purpose="studio_eval",
            )
        return caught.exception.code

    def test_an_unknown_target_is_refused_not_widened(self) -> None:
        # Inverted from the earlier build: degrading here would silently run the
        # whole flow, including everything downstream of the step the user asked
        # to isolate.
        self.assertEqual(
            self._refusal(workflow_v2_target_node_id="nope"),
            "workflow_test_target_unknown",
        )

    def test_a_missing_target_is_refused_not_widened(self) -> None:
        self.assertEqual(self._refusal(), "workflow_test_target_missing")

    def test_an_unreadable_scope_name_is_refused(self) -> None:
        with self.assertRaises(WorkflowV2ScopeRefused) as caught:
            resolve_workflow_v2_test_scope(
                _chain(),
                runtime_options={"workflow_v2_test_scope": "half_of_it"},
                run_purpose="studio_eval",
            )
        self.assertEqual(caught.exception.code, "workflow_test_scope_unknown")

    def test_a_refusal_leads_with_its_stable_code(self) -> None:
        # The run's persisted error_text has to stay machine-readable.
        with self.assertRaises(WorkflowV2ScopeRefused) as caught:
            resolve_workflow_v2_test_scope(
                _chain(),
                runtime_options=_options(workflow_v2_target_node_id="nope"),
                run_purpose="studio_eval",
            )
        self.assertTrue(str(caught.exception).startswith("workflow_test_target_unknown"))

    def test_a_simulated_value_must_match_the_declared_output_type(self) -> None:
        # `template_transform.text` is text; a number is not silently accepted.
        self.assertEqual(
            self._refusal(
                workflow_v2_target_node_id="b",
                workflow_v2_seeded_outputs={"a": {"outputs": {"text": 12}}},
            ),
            "workflow_test_mock_type_mismatch",
        )

        ok_plan = resolve_workflow_v2_test_scope(
            _chain(),
            runtime_options=_options(
                workflow_v2_target_node_id="b",
                workflow_v2_seeded_outputs={"a": {"outputs": {"text": "写好的内容"}}},
            ),
            run_purpose="studio_eval",
        )
        self.assertEqual(ok_plan.seeded["a"]["outputs"], {"text": "写好的内容"})

    def test_an_output_the_step_does_not_declare_is_refused(self) -> None:
        self.assertEqual(
            self._refusal(
                workflow_v2_target_node_id="b",
                workflow_v2_seeded_outputs={"a": {"outputs": {"invented": "x"}}},
            ),
            "workflow_test_mock_output_unknown",
        )

    def test_a_partially_simulated_step_is_refused(self) -> None:
        # `start_input` here declares one field; supplying none of them is not a
        # simulation of that step.
        self.assertEqual(
            self._refusal(
                workflow_v2_target_node_id="a",
                workflow_v2_seeded_outputs={"start": {"outputs": {}}},
            ),
            "workflow_test_mock_incomplete",
        )

    def test_a_simulated_step_outside_the_graph_is_refused(self) -> None:
        self.assertEqual(
            self._refusal(
                workflow_v2_target_node_id="b",
                workflow_v2_seeded_outputs={"ghost": {"outputs": {"text": "x"}}},
            ),
            "workflow_test_mock_step_unknown",
        )


class ResumeIsHostDerivedTests(unittest.TestCase):
    """从这里继续 never takes an executable value from the request."""

    def _resume_options(self, **extra) -> dict:
        return {
            "workflow_v2_test_scope": TEST_SCOPE_RESUME,
            "workflow_v2_target_node_id": "b",
            **extra,
        }

    def test_a_resume_without_the_original_run_id_is_refused(self) -> None:
        with self.assertRaises(WorkflowV2ScopeRefused) as caught:
            resolve_workflow_v2_test_scope(
                _chain(),
                runtime_options=self._resume_options(),
                run_purpose="studio_eval",
            )
        self.assertEqual(caught.exception.code, "workflow_resume_run_missing")

    def test_a_forged_client_seed_is_ignored_entirely(self) -> None:
        # The host re-reads the original run; whatever the browser sent about
        # the reused values never reaches the plan.
        derived = {"a": {"outputs": {"text": "来自原始运行"}, "active_ports": ["default"], "source": "resume"}}
        with patch(
            "app.services.general_workflow_v2_studio_projection.build_workflow_v2_resume_plan",
            return_value={"can_resume": True, "seeded_outputs": derived},
        ) as resolver:
            plan = resolve_workflow_v2_test_scope(
                _chain(),
                runtime_options=self._resume_options(
                    workflow_v2_resume_run_id="run-old",
                    workflow_v2_seeded_outputs={"a": {"outputs": {"text": "浏览器伪造"}}},
                ),
                run_purpose="studio_eval",
                conn=object(),
                skill_id="sk-1",
                version_id="sv-1",
                user_id="u1",
            )
        self.assertEqual(plan.seeded, derived, "only the host-derived values are used")
        self.assertEqual(plan.test_scope, TEST_SCOPE_RESUME)
        # 从这里继续 is a real continuation: it still has to reach 输出.
        self.assertFalse(plan.stop_at_target)
        kwargs = resolver.call_args.kwargs
        self.assertTrue(kwargs["include_seeds"], "the runtime asks for the executable values")
        self.assertEqual(kwargs["run_id"], "run-old")
        self.assertEqual(kwargs["user_id"], "u1")

    def test_a_refused_resume_fails_closed_with_the_resolver_code(self) -> None:
        with patch(
            "app.services.general_workflow_v2_studio_projection.build_workflow_v2_resume_plan",
            return_value={"can_resume": False, "blocking_code": "workflow_resume_definition_changed"},
        ):
            with self.assertRaises(WorkflowV2ScopeRefused) as caught:
                resolve_workflow_v2_test_scope(
                    _chain(),
                    runtime_options=self._resume_options(workflow_v2_resume_run_id="run-old"),
                    run_purpose="studio_eval",
                    conn=object(),
                    skill_id="sk-1",
                    version_id="sv-1",
                    user_id="u1",
                )
        self.assertEqual(caught.exception.code, "workflow_resume_definition_changed")

    def test_a_wrong_owner_is_refused(self) -> None:
        with patch(
            "app.services.general_workflow_v2_studio_projection.build_workflow_v2_resume_plan",
            side_effect=PermissionError("resource_access_denied"),
        ):
            with self.assertRaises(WorkflowV2ScopeRefused) as caught:
                resolve_workflow_v2_test_scope(
                    _chain(),
                    runtime_options=self._resume_options(workflow_v2_resume_run_id="run-old"),
                    run_purpose="studio_eval",
                    conn=object(),
                    skill_id="sk-1",
                    version_id="sv-1",
                    user_id="someone-else",
                )
        self.assertEqual(caught.exception.code, "resource_access_denied")

    def test_a_run_from_another_version_is_refused(self) -> None:
        with patch(
            "app.services.general_workflow_v2_studio_projection.build_workflow_v2_resume_plan",
            side_effect=LookupError("run_not_found"),
        ):
            with self.assertRaises(WorkflowV2ScopeRefused) as caught:
                resolve_workflow_v2_test_scope(
                    _chain(),
                    runtime_options=self._resume_options(workflow_v2_resume_run_id="run-old"),
                    run_purpose="studio_eval",
                    conn=object(),
                    skill_id="sk-1",
                    version_id="sv-other",
                    user_id="u1",
                )
        self.assertEqual(caught.exception.code, "workflow_resume_run_not_found")

    def test_a_production_run_ignores_a_resume_request(self) -> None:
        plan = resolve_workflow_v2_test_scope(
            _chain(),
            runtime_options=self._resume_options(workflow_v2_resume_run_id="run-old"),
            run_purpose="production_review",
        )
        self.assertEqual(plan.test_scope, TEST_SCOPE_FULL_WORKFLOW)
        self.assertEqual(plan.seeded, {})


def _chain_with_downstream_write() -> dict:
    """start → a → write(外部写入) → out.

    The shape that makes a silent widening dangerous: honouring 只测试所选步骤
    on ``a`` must never reach ``write``.
    """

    return definition(
        [
            start(),
            template("a", "A:{{v}}", {"v": ref("start", "question")}),
            node("write", "external_action", {
                "connection_id": "conn-1",
                "operation_id": "op-1",
                "effect": "write",
                "input_mapping": {"body": ref("a", "text")},
            }),
            output("out", fields=[{
                "key": "answer", "label": "回答", "value_ref": ref("write", "status"),
                "primary": True, "nullable": False,
            }]),
        ],
        [
            edge("e1", "start", "a"),
            edge("e2", "a", "write"),
            edge("e3", "write", "out"),
        ],
        frozen={"external_operations": {"write": {
            "connection_id": "conn-1", "operation_id": "op-1", "effect": "write",
        }}},
    )


class RefusedNarrowingRunsNothingTests(unittest.TestCase):
    """A refusal happens before the scheduler, so no step executes at all."""

    def _run_and_capture_executors(self, options: dict):
        from app.services import general_workflow_v2_executors as executors

        called: list[str] = []
        wrapped = {
            name: (lambda *a, _n=name, _f=fn, **k: (called.append(_n), _f(*a, **k))[1])
            for name, fn in executors.NODE_EXECUTORS.items()
        }
        with workflow_v2_harness() as harness:
            with patch.dict(executors.NODE_EXECUTORS, wrapped, clear=False):
                with self.assertRaises(WorkflowV2ScopeRefused) as caught:
                    run(harness, _chain_with_downstream_write(), runtime_options=options)
        return caught.exception, called, harness

    def test_an_unknown_target_never_reaches_the_external_write(self) -> None:
        error, called, harness = self._run_and_capture_executors(
            {"workflow_v2_test_scope": TEST_SCOPE_SELECTED_STEP,
             "workflow_v2_target_node_id": "typo"},
        )
        self.assertEqual(error.code, "workflow_test_target_unknown")
        self.assertEqual(called, [], "no step ran, so nothing was written anywhere")
        self.assertEqual(harness["record"].checkpoints, [])

    def test_a_bad_simulated_value_never_reaches_the_external_write(self) -> None:
        error, called, _ = self._run_and_capture_executors(
            {"workflow_v2_test_scope": TEST_SCOPE_SELECTED_STEP,
             "workflow_v2_target_node_id": "write",
             "workflow_v2_seeded_outputs": {"a": {"outputs": {"text": 7}}}},
        )
        self.assertEqual(error.code, "workflow_test_mock_type_mismatch")
        self.assertEqual(called, [])


class ScopedRunTests(unittest.TestCase):
    def test_only_the_closure_runs_and_the_run_stops_at_the_target(self) -> None:
        with workflow_v2_harness() as harness:
            result = run(
                harness,
                _chain(),
                runtime_options=_options(workflow_v2_target_node_id="a"),
            )
            trace = result["workflow_trace"]
        executed = {entry["node_id"] for entry in trace["nodes"]}
        self.assertEqual(executed, {"start", "a"}, "only the target's prerequisites run")
        self.assertNotIn("b", executed, "nothing downstream of the target runs")
        self.assertNotIn("out", executed, "the 输出 step is not part of a selected-step test")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["output_object"], {"text": "A:指南怎么说"})

    def test_a_simulated_upstream_step_is_not_executed(self) -> None:
        with workflow_v2_harness() as harness:
            result = run(
                harness,
                _chain(),
                runtime_options=_options(
                    workflow_v2_target_node_id="b",
                    workflow_v2_seeded_outputs={"a": {"outputs": {"text": "模拟内容"}}},
                ),
            )
            trace = result["workflow_trace"]
        by_node = {entry["node_id"]: entry for entry in trace["nodes"]}
        self.assertEqual(set(by_node), {"a", "b"}, "the simulated step's own upstream does not run")
        self.assertTrue(by_node["a"].get("reused"), "the simulated step is marked as not re-executed")
        self.assertEqual(result["output_object"], {"text": "B:模拟内容"})

    def test_the_proof_records_the_scope_that_really_ran(self) -> None:
        with workflow_v2_harness() as harness:
            run(harness, _chain(), runtime_options=_options(workflow_v2_target_node_id="a"))
            proof = harness["record"].snapshot_writes[0]["workflow_v2_proof"]
        self.assertEqual(proof["test_scope"], TEST_SCOPE_SELECTED_STEP)
        self.assertEqual(proof["target_node_id"], "a")

    def test_a_full_run_still_records_the_full_scope(self) -> None:
        with workflow_v2_harness() as harness:
            run(harness, _chain())
            proof = harness["record"].snapshot_writes[0]["workflow_v2_proof"]
        self.assertEqual(proof["test_scope"], TEST_SCOPE_FULL_WORKFLOW)
        self.assertIsNone(proof["target_node_id"])


class ResumeCaptureTests(unittest.TestCase):
    def test_a_studio_run_keeps_reusable_values_in_the_trace(self) -> None:
        with workflow_v2_harness() as harness:
            result = run(harness, _chain())
        by_node = {entry["node_id"]: entry for entry in result["workflow_trace"]["nodes"]}
        self.assertEqual(by_node["a"]["resume_outputs"], {"text": "A:指南怎么说"})

    def test_a_production_run_keeps_no_values_in_the_trace(self) -> None:
        with workflow_v2_harness() as harness:
            result = run(harness, _chain(), run_purpose="production_review")
        for entry in result["workflow_trace"]["nodes"]:
            self.assertNotIn("resume_outputs", entry)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
