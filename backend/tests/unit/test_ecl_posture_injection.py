"""A3.1: divergence-posture injection into the tool-runtime system prompt.

Only when ECL is active (via _ecl_active_config: flag ON + version declares enabled:true)
does the tool_runtime branch append the posture to the system prompt. Flag-off /
enabled-false = byte-identical to today. Drives the real _execute_deep_agent call site
(heavy upstream helpers stubbed) and asserts what run_tool_runtime_agent receives.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch


def _posture_marker() -> str:
    from app.services.general_task_service import _ECL_DIVERGENCE_POSTURE

    return _ECL_DIVERGENCE_POSTURE.splitlines()[0]


class TestEclPostureInjection(unittest.TestCase):
    def _system_prompt_seen(self, *, flag_on, ecl_json):
        from app.services import general_task_service as gts

        version = {
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "evidence_convergence_json": ecl_json,
        }
        with patch.object(
            gts, "get_settings",
            return_value=SimpleNamespace(evidence_convergence_enabled=flag_on),
        ), patch.object(gts, "_build_system_prompt", return_value="BASE_PROMPT"), \
                patch.object(gts, "_extract_model_config", return_value={}), \
                patch.object(gts, "_resolve_version_authoring_bundle", return_value=None), \
                patch.object(gts, "_resolve_execution_protocol", return_value="tool_runtime_v1"), \
                patch(
                    "app.services.deep_agent_tool_runtime_service.run_tool_runtime_agent",
                    return_value={"ok": True},
                ) as mock_run:
            gts._execute_deep_agent(
                run_id="r", version=version, input_text="hi",
                bound_files_snapshot_json=None, conn=None,
            )
        self.assertTrue(mock_run.called)
        return mock_run.call_args.kwargs["system_prompt"]

    def test_injected_when_active(self):
        sp = self._system_prompt_seen(flag_on=True, ecl_json='{"enabled": true}')
        self.assertIn("BASE_PROMPT", sp)         # author prompt preserved
        self.assertIn(_posture_marker(), sp)     # posture appended

    def test_not_injected_when_flag_off(self):
        self.assertEqual(
            self._system_prompt_seen(flag_on=False, ecl_json='{"enabled": true}').strip(),
            "BASE_PROMPT",
        )

    def test_not_injected_when_enabled_false(self):
        self.assertEqual(
            self._system_prompt_seen(flag_on=True, ecl_json='{"enabled": false}').strip(),
            "BASE_PROMPT",
        )


if __name__ == "__main__":
    unittest.main()
