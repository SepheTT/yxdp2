"""A2.5: ECL runtime input seam — no-op passthrough into run_tool_runtime_agent.

Phase A only *threads* evidence_convergence (a parsed dict | None) into the tool
runtime entrypoint; nothing consumes it yet (A4 does). These tests pin the wiring
so it can't silently rot:

1. the entrypoint signature gains the `evidence_convergence` keyword;
2. the REAL _execute_deep_agent call site parses version.evidence_convergence_json
   into a dict ONLY when the global flag is ON, and degrades dirty data / flag-OFF
   to None so a previously-runnable deep_agent run can never break.

The call-chain test drives the real _execute_deep_agent body and asserts what the
(patched) run_tool_runtime_agent receives — a signature-only check would not prove
the parse actually happens (R9-P1-1). Heavy, unrelated upstream helpers are stubbed
so only the ECL parse + passthrough is exercised.
"""
from __future__ import annotations

import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import patch


class TestRunTimeSignature(unittest.TestCase):
    def test_signature_has_evidence_convergence(self):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent

        params = inspect.signature(run_tool_runtime_agent).parameters
        self.assertIn("evidence_convergence", params)


class TestEclRuntimePassthrough(unittest.TestCase):
    def _drive(self, *, flag_on: bool, ecl_json):
        """Run the real _execute_deep_agent to its run_tool_runtime_agent call,
        returning the evidence_convergence kwarg the entrypoint received."""
        from app.services import general_task_service as gts

        version = {
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "evidence_convergence_json": ecl_json,
        }
        with patch.object(
            gts, "get_settings",
            return_value=SimpleNamespace(evidence_convergence_enabled=flag_on),
        ), patch.object(gts, "_build_system_prompt", return_value=""), \
                patch.object(gts, "_extract_model_config", return_value={}), \
                patch.object(gts, "_resolve_version_authoring_bundle", return_value=None), \
                patch.object(gts, "_resolve_execution_protocol", return_value="tool_runtime_v1"), \
                patch(
                    "app.services.deep_agent_tool_runtime_service.run_tool_runtime_agent",
                    return_value={"ok": True},
                ) as mock_run:
            gts._execute_deep_agent(
                run_id="r-ecl",
                version=version,
                input_text="hi",
                bound_files_snapshot_json=None,
                conn=None,
            )
        self.assertTrue(mock_run.called, "run_tool_runtime_agent was not reached")
        return mock_run.call_args.kwargs.get("evidence_convergence")

    def test_flag_on_good_string_becomes_dict(self):
        ecl = self._drive(flag_on=True, ecl_json='{"enabled": true, "kb_ref": "k"}')
        self.assertIsInstance(ecl, dict)
        self.assertIs(ecl["enabled"], True)

    def test_flag_off_passes_none_even_with_valid_config(self):
        ecl = self._drive(flag_on=False, ecl_json='{"enabled": true, "kb_ref": "k"}')
        self.assertIsNone(ecl)

    def test_flag_on_dirty_data_degrades_to_none(self):
        for bad in ("not json{", '"just a string"', "[]", "", None):
            with self.subTest(bad=bad):
                ecl = self._drive(flag_on=True, ecl_json=bad)
                self.assertIsNone(ecl, f"dirty ecl_json {bad!r} should degrade to None")


if __name__ == "__main__":
    unittest.main()
