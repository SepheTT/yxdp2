from __future__ import annotations

import json
import unittest




@unittest.skip("retired Python Default Agent chat path removed by 7866359a6; current Pi chat has separate Host/adapter tests")
class DefaultAgentChatFailureProjectionTests(unittest.TestCase):
    def setUp(self):
        from app.api.v1.chat import _restore_default_agent_recorded_failure
        globals()["_restore_default_agent_recorded_failure"] = _restore_default_agent_recorded_failure

    def test_unified_trace_is_preferred_over_legacy_agent_trace(self) -> None:
        result = _restore_default_agent_recorded_failure(
            run_id="run-failed",
            run_row={
                "run_id": "run-failed",
                "status": "failed",
                "output": "",
                "error_text": "当前不可自动执行",
                "trace_json": json.dumps({
                    "trace_version": "phase1_v2",
                    "agent_trace": {"steps": [{"tool": "terminal_result_failure", "status": "failed"}]},
                }),
                "agent_trace_json": json.dumps({"steps": [{"tool": "legacy"}]}),
                "output_artifacts_json": json.dumps([]),
                "warnings_json": json.dumps(["terminal_result_failed"]),
            },
        )

        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["output"], "⚠️ Agent 执行失败: 当前不可自动执行")
        self.assertEqual(result["trace"]["steps"][0]["tool"], "terminal_result_failure")
        self.assertNotEqual(result["trace"]["steps"][0]["tool"], "legacy")

    def test_legacy_agent_trace_is_used_when_unified_trace_is_absent(self) -> None:
        result = _restore_default_agent_recorded_failure(
            run_id="run-legacy-failed",
            run_row={
                "run_id": "run-legacy-failed",
                "status": "failed",
                "output": "partial output",
                "error_text": "legacy failure",
                "trace_json": None,
                "agent_trace_json": json.dumps({"steps": [{"tool": "legacy", "status": "failed"}]}),
                "output_artifacts_json": json.dumps([{"name": "partial.txt"}]),
                "warnings_json": None,
            },
        )

        self.assertEqual(result["output"], "partial output")
        self.assertEqual(result["trace"]["steps"][0]["tool"], "legacy")
        self.assertEqual(result["artifacts"], [{"name": "partial.txt"}])

    def test_unpersisted_or_wrong_run_is_not_recovered(self) -> None:
        self.assertIsNone(
            _restore_default_agent_recorded_failure(
                run_id="run-missing",
                run_row=None,
                partial_trace={"steps": []},
            )
        )
        self.assertIsNone(
            _restore_default_agent_recorded_failure(
                run_id="run-expected",
                run_row={"run_id": "run-other", "status": "failed"},
            )
        )


if __name__ == "__main__":
    unittest.main()
