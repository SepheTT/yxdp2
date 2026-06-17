from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestRunToolContextWiring(unittest.TestCase):
    def _drive_execute_deep_agent(self, **kwargs):
        from app.services import general_task_service as gts

        version = {
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "agent_policy_json": "{}",
        }
        with patch.object(
            gts,
            "get_settings",
            return_value=SimpleNamespace(evidence_convergence_enabled=False),
        ), patch.object(gts, "_build_system_prompt", return_value="system"), \
                patch.object(gts, "_extract_model_config", return_value={}), \
                patch.object(gts, "_resolve_version_authoring_bundle", return_value=None), \
                patch.object(gts, "_resolve_execution_protocol", return_value="tool_runtime_v1"), \
                patch(
                    "app.services.deep_agent_tool_runtime_service.run_tool_runtime_agent",
                    return_value={"output": "ok", "artifacts": [], "warnings": []},
                ) as mock_run:
            result = gts._execute_deep_agent(
                run_id=kwargs.pop("run_id", "run-ctx"),
                version=version,
                input_text="hi",
                bound_files_snapshot_json=None,
                conn=None,
                **kwargs,
            )
        self.assertEqual(result["output"], "ok")
        self.assertTrue(mock_run.called, "run_tool_runtime_agent was not reached")
        return mock_run.call_args.kwargs["run_tool_context"]

    def test_execute_deep_agent_passes_run_identity_to_tool_runtime(self):
        from app.services.tool_runtime.run_tool_context import RunToolContext

        ctx = self._drive_execute_deep_agent(
            run_id="run-identity",
            run_user_id="user-1",
            run_is_admin=True,
            run_department_id="dept-1",
        )

        self.assertIsInstance(ctx, RunToolContext)
        self.assertEqual(ctx.run_id, "run-identity")
        self.assertEqual(ctx.user_id, "user-1")
        self.assertTrue(ctx.is_admin)
        self.assertEqual(ctx.department_id, "dept-1")

    def test_execute_deep_agent_normalizes_missing_user_to_system(self):
        ctx = self._drive_execute_deep_agent()

        self.assertEqual(ctx.user_id, "system")
        self.assertFalse(ctx.is_admin)
        self.assertIsNone(ctx.department_id)

    def test_signatures_expose_context_parameter(self):
        from app.services import general_task_service as gts
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        execute_params = inspect.signature(gts._execute_deep_agent).parameters
        runtime_params = inspect.signature(run_tool_runtime_agent).parameters

        self.assertIn("run_user_id", execute_params)
        self.assertIn("run_is_admin", execute_params)
        self.assertIn("run_department_id", execute_params)
        self.assertIn("run_tool_context", runtime_params)

    def test_background_runner_loads_department_id_from_general_run(self):
        from app.services import general_task_service as gts

        source = inspect.getsource(gts._run_task)

        self.assertIn("gr.department_id", source)
        self.assertIn("task_department_id", source)
        self.assertIn("run_department_id=task_department_id", source)


if __name__ == "__main__":
    unittest.main()
