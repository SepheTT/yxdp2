"""Optional per-run total-token cap (hospital batch items) on the mainline frozen run limits; no database."""
import unittest
from types import SimpleNamespace

from app.services.runtime_limits import apply_budget, cap_run_tokens, derive_budget, record_text_budget
from app.services.tool_loop_budget import ToolLoopBudget


def record_frozen():
    frozen = derive_budget(dict(S=100_000, O=8_000, capacity_source="test"), route="record", checks=[])
    frozen.update(C_base=frozen["C"], C_source="original_formula")
    return frozen


class RunTokenCapTests(unittest.TestCase):
    def test_absent_cap_leaves_the_frozen_budget_unchanged(self):
        frozen = record_frozen()
        self.assertIs(cap_run_tokens(frozen, None), frozen)
        self.assertNotIn("cumulative_usage", frozen)

    def test_cap_survives_the_record_text_widening_at_launch(self):
        capped = cap_run_tokens(record_frozen(), 500_000)
        widened = record_text_budget(capped, {"record_text_chars": 180_000})
        self.assertEqual(widened["C"], 500_000)
        self.assertEqual(widened["cumulative_usage"], "total_tokens")

    def test_capped_run_counts_input_and_output_against_the_cap(self):
        loop = ToolLoopBudget(SimpleNamespace())
        apply_budget(loop, cap_run_tokens(record_frozen(), 300_000))
        self.assertTrue(loop.total_token_budget)
        self.assertEqual(loop.max_total_input, 300_000)

    def test_cap_also_bounds_a_pool_rederived_by_object_count(self):
        loop = ToolLoopBudget(SimpleNamespace())
        apply_budget(loop, cap_run_tokens(record_frozen(), 300_000), objects=40)
        self.assertTrue(loop.total_token_budget)
        self.assertEqual(loop.max_total_input, 300_000)
        self.assertEqual(loop.frozen_limits["C"], 300_000)

    def test_uncapped_record_run_keeps_its_input_only_budget(self):
        loop = ToolLoopBudget(SimpleNamespace())
        apply_budget(loop, record_frozen())
        self.assertFalse(loop.total_token_budget)


    def test_packet_pool_adds_the_run_cap_as_one_more_ceiling(self):
        from unittest.mock import patch
        import json
        from app.services import runtime_limits as limits

        written = {}
        conn = SimpleNamespace(commit=lambda: None)
        row = {"options_json": json.dumps({limits.RUN_TOKEN_CAP_OPTION: 300_000})}
        with patch("app.core.database.fetch_one", return_value=row), \
                patch.object(limits, "execute", side_effect=lambda c, sql, params: written.update(options=params[0])):
            limits.freeze_packet_pool(conn, "r1", {"total_token_limit": 900_000})
        pool = json.loads(written["options"])["_runtime_input_pool"]
        self.assertEqual(pool["packet_limits"], {"total_token_limit": 900_000, "run_token_cap": 300_000})
        self.assertIsNotNone(limits.packet_budget_block(pool, 300_001))
        self.assertIsNone(limits.packet_budget_block(pool, 300_000))

    def test_packet_pool_without_cap_is_unchanged(self):
        from unittest.mock import patch
        import json
        from app.services import runtime_limits as limits

        written = {}
        with patch("app.core.database.fetch_one", return_value={"options_json": "{}"}), \
                patch.object(limits, "execute", side_effect=lambda c, sql, params: written.update(options=params[0])):
            limits.freeze_packet_pool(SimpleNamespace(commit=lambda: None), "r1", {"total_token_limit": 900_000})
        self.assertEqual(json.loads(written["options"])["_runtime_input_pool"]["packet_limits"],
                         {"total_token_limit": 900_000})

    def test_workflow_pool_and_every_step_are_bounded_by_the_cap(self):
        from app.services.runtime_limits import RUN_TOKEN_CAP_OPTION, cap_workflow_limits, run_cap_total

        workflow = dict(skills={"a": record_frozen()}, T=7200, C=1_080_000)
        self.assertIs(cap_workflow_limits(workflow, None), workflow)
        capped = cap_workflow_limits(workflow, 500_000)
        self.assertEqual(capped["C"], 500_000)
        self.assertEqual(capped["skills"]["a"]["C_cap"], 500_000)
        self.assertEqual(capped["skills"]["a"]["cumulative_usage"], "total_tokens")
        self.assertEqual(run_cap_total(2_000_000, {RUN_TOKEN_CAP_OPTION: 500_000}), 500_000)
        self.assertEqual(run_cap_total(2_000_000, {}), 2_000_000)


class LaunchWiringTests(unittest.TestCase):
    def test_batch_launch_freezes_the_cap_into_the_run_options(self):
        from contextlib import nullcontext
        from unittest.mock import patch
        from app.services import agent_task_service as tasks
        from app.services.runtime_limits import RUN_TOKEN_CAP_OPTION

        with patch.object(tasks, "get_conn", return_value=nullcontext(object())), \
                patch.object(tasks, "load_user", return_value=SimpleNamespace(user_id="u1")), \
                patch("app.services.medcase_read_state.require_case_version",
                      return_value={"encounter_id": "e1", "version_id": "v1"}), \
                patch.object(tasks, "_load_runnable_version", return_value={"skill_version_id": "sv1"}), \
                patch.object(tasks, "_encounter_field_key", return_value="record"), \
                patch.object(tasks, "create_general_task", return_value={"run_id": "r1"}) as create:
            tasks.submit_agent_task(user_id="u1", skill_id="s1", hospital_case_id="MC1", medcase_id="m1",
                                    token_cap=720_000)
        self.assertEqual(create.call_args.args[1]["options"][RUN_TOKEN_CAP_OPTION], 720_000)


if __name__ == "__main__":
    unittest.main()
