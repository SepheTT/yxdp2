"""Every runtime receives the skill's own rules, not only skills with hospital local rules."""
from tests.support import test_env  # noqa: F401
import unittest
from types import SimpleNamespace
from unittest.mock import patch


class RuntimeVersionRulesTests(unittest.TestCase):
    def drive(self, version):
        from app.services import general_task_service as gts
        with patch.object(gts, "get_settings", return_value=SimpleNamespace(evidence_convergence_enabled=False)), \
                patch.object(gts, "_build_system_prompt", return_value=""), \
                patch.object(gts, "_extract_model_config", return_value={}), \
                patch.object(gts, "_resolve_version_authoring_bundle", return_value=None), \
                patch.object(gts, "_resolve_execution_protocol", return_value="tool_runtime_v1"), \
                patch("app.services.deep_agent_tool_runtime_service.run_tool_runtime_agent",
                      return_value={"ok": True}) as run:
            gts._execute_deep_agent(run_id="r-rules", version=version, input_text="hi",
                                    bound_files_snapshot_json=None, conn=None)
        return run.call_args.kwargs["version_meta"]

    def test_rules_reach_the_runtime_without_local_rule_config(self):
        meta = self.drive(dict(runtime_mode="deep_agent", execution_protocol="tool_runtime_v1",
                               logic_notes="## 判定口径\n合成规则一句。"))
        self.assertEqual(meta["logic_notes"], "## 判定口径\n合成规则一句。")

    def test_a_version_without_rules_passes_none(self):
        meta = self.drive(dict(runtime_mode="deep_agent", execution_protocol="tool_runtime_v1"))
        self.assertIsNone(meta["logic_notes"])


if __name__ == "__main__":
    unittest.main()
