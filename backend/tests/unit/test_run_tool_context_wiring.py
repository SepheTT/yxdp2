from __future__ import annotations

import inspect
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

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

    def test_execute_deep_agent_passes_case_context_snapshot_to_tool_runtime(self):
        snapshot = {
            "schema_version": "case_context_snapshot_v1",
            "source": "synthetic_eval",
            "patient_context": {"age": 72},
        }

        ctx = self._drive_execute_deep_agent(case_context_snapshot=snapshot)

        self.assertEqual(ctx.case_context_snapshot, snapshot)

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
        self.assertIn("case_context_snapshot", execute_params)
        self.assertIn("run_tool_context", runtime_params)

    def test_options_cannot_carry_case_context_snapshot(self):
        from app.services import general_task_service as gts

        self.assertTrue(gts._contains_case_context_snapshot_key({"case_context_snapshot": {}}))
        self.assertTrue(gts._contains_case_context_snapshot_key({"skill_run_context": {"case_context_snapshot": {}}}))
        self.assertFalse(gts._contains_case_context_snapshot_key({"skill_run_context": {"kb_scope": {}}}))

    def test_run_skill_sync_threads_tool_runtime_context_to_execute_deep_agent(self):
        from app.services import general_task_service as gts

        snapshot = {
            "schema_version": "case_context_snapshot_v1",
            "source": "synthetic_eval",
            "patient_context": {"age": 72},
        }
        captured: dict = {}

        def _fake_execute_deep_agent(*args, **kwargs):
            captured.update(kwargs)
            return {"output": "ok", "artifacts": [], "warnings": [], "trace": {}, "sandbox_session_id": None}

        version = {
            "skill_version_id": "sv-1",
            "skill_id": "sk-1",
            "runtime_mode": "deep_agent",
            "runtime_status": "ready",
            "execution_protocol": "tool_runtime_v1",
            "bundle_root_path": "/tmp/synthetic-bundle",
        }
        conn = MagicMock()
        conn.commit = MagicMock()

        with patch.object(gts, "_ensure_skill_runs_create_accept"), \
                patch.object(gts, "_enrich_version_with_skill_metadata", side_effect=lambda conn, version, **kw: version), \
                patch.object(gts, "_build_file_role_context", return_value={"system": "", "data": "", "has_visible_samples": False}), \
                patch("app.services.general_agent_runtime_service.resolve_bound_files", return_value=[]), \
                patch.object(gts, "fetch_one", side_effect=lambda conn, sql, *a: {"run_id": "run-ctx"} if "UPDATE general_runs" in sql else None), \
                patch.object(gts, "execute"), \
                patch.object(gts, "append_general_run_event"), \
                patch.object(gts, "_execute_deep_agent", side_effect=_fake_execute_deep_agent):
            gts.run_skill_sync(
                conn,
                skill_id="sk-1",
                version=version,
                input_text="hi",
                lifecycle_enforcement="allow_non_active",
                run_purpose="eval",
                options_override={"ordinary": "option"},
                tool_runtime_context={"case_context_snapshot": snapshot},
            )

        self.assertEqual(captured.get("case_context_snapshot")["source"], "synthetic_eval")
        self.assertEqual(captured.get("case_context_snapshot")["patient_context"], {"age": 72})
        self.assertEqual(captured.get("runtime_options"), {"ordinary": "option", "kb_scope": {"doc_ids": [], "collection_ids": []}})

    def test_background_runner_threads_department_id_into_execute_deep_agent(self):
        """Behavioral: drive _run_task with a mocked general_runs row and assert
        the queued path both SELECTs department_id and threads it through to
        _execute_deep_agent(run_department_id=...). Not a source-string assertion."""
        from app.services import general_task_service as gts

        run_row = {
            "user_id": "user-bg",
            "caller_is_admin": 1,
            "department_id": "dept-bg",
            "bound_files_snapshot_json": None,
            "input_files_json": None,
            "file_role_context_snapshot": '{"system": "", "data": ""}',
            "run_purpose": "production_review",
            "external_run_id": "",
            "runtime_origin": "internal",
            "skill_status": "published",
            "skill_archived_at": None,
        }
        captured: dict = {}

        def _fake_execute_deep_agent(*args, **kwargs):
            captured.update(kwargs)
            return {"output": "ok", "artifacts": [], "warnings": [], "trace": {}, "sandbox_session_id": None}

        @contextmanager
        def _fake_conn_ctx():
            yield MagicMock()

        # 1st fetch_one = queued->running CAS (truthy to proceed); 2nd = identity SELECT;
        # 3rd = terminal happy-path UPDATE ... RETURNING.
        fetch_one_mock = MagicMock(side_effect=[{"run_id": "bg-1"}, run_row, {"run_id": "bg-1"}])

        with patch.object(gts, "get_conn", _fake_conn_ctx), \
                patch.object(gts, "fetch_one", fetch_one_mock), \
                patch.object(gts, "append_general_run_event"), \
                patch.object(gts, "_assert_skill_active_published"), \
                patch.object(gts, "_enrich_version_with_skill_metadata", side_effect=lambda conn, version, **kw: version), \
                patch.object(gts, "_execute_deep_agent", side_effect=_fake_execute_deep_agent):
            gts._run_task(
                "bg-1",
                {"input_text": "hi", "options": {}},
                {"runtime_mode": "deep_agent", "skill_id": "s-1"},
            )

        # Identity threaded into the runtime entry from the general_runs row.
        self.assertEqual(captured.get("run_user_id"), "user-bg")
        self.assertTrue(captured.get("run_is_admin"))
        self.assertEqual(captured.get("run_department_id"), "dept-bg")

        # The identity SELECT (2nd fetch_one call) actually queries department_id at runtime.
        identity_select_sql = fetch_one_mock.call_args_list[1].args[1]
        self.assertIn("department_id", identity_select_sql)


if __name__ == "__main__":
    unittest.main()
