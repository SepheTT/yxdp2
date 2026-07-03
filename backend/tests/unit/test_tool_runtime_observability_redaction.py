from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.deep_agent_tool_runtime_service import (  # noqa: E402
    _record_required_coverage_event,
    _tool_args_for_observability,
)
from app.services.tool_runtime.file_tools import QUERY_SQLITE_READONLY_TOOL_NAME  # noqa: E402
from app.services.tool_runtime.required_coverage import evaluate_required_coverage  # noqa: E402
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext  # noqa: E402


def _dispatch_ctx() -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy={},
        version_meta={},
    )


class TestToolRuntimeObservabilityRedaction(unittest.TestCase):
    def test_write_file_observability_args_redact_content(self):
        args = {"path": "/output/report.md", "content": "NEEDLE_XYZ" + "x" * 1000, "append": False}

        observed = _tool_args_for_observability("write_file", args)

        self.assertEqual(observed["path"], "/output/report.md")
        self.assertEqual(observed["append"], False)
        self.assertEqual(observed["content"], {"chars": len(args["content"])})
        self.assertNotIn("NEEDLE_XYZ", str(observed))
        self.assertIs(args["content"].startswith("NEEDLE_XYZ"), True)

    def test_execute_command_observability_args_truncate_long_command(self):
        command = "python /skill/scripts/tool.py " + "x" * 700

        observed = _tool_args_for_observability("execute_command", {"command": command, "timeout": 30})

        self.assertLessEqual(len(observed["command"]), 500)
        self.assertEqual(observed["command_chars"], len(command))
        self.assertIs(observed["command_truncated"], True)
        self.assertEqual(observed["timeout"], 30)

    def test_sqlite_observability_args_truncate_long_sql(self):
        sql = "SELECT * FROM medication WHERE note LIKE '%" + ("x" * 400) + "%'"

        observed = _tool_args_for_observability(
            QUERY_SQLITE_READONLY_TOOL_NAME,
            {"path": "/input/case.sqlite", "sql": sql, "max_rows": 10},
        )

        self.assertEqual(observed["path"], "/input/case.sqlite")
        self.assertEqual(observed["max_rows"], 10)
        self.assertLessEqual(len(observed["sql"]), 200)
        self.assertEqual(observed["sql_chars"], len(sql))
        self.assertIs(observed["sql_truncated"], True)

    def test_coverage_records_raw_write_file_content(self):
        ctx = _dispatch_ctx()
        args = {"path": "/output/a.md", "content": "NEEDLE_XYZ" + "x" * 1000}

        _record_required_coverage_event(ctx, step=1, tool_name="write_file", tool_args=args)

        self.assertIn("NEEDLE_XYZ", ctx.coverage_events[-1]["args"]["content"])

    def test_coverage_args_contains_matches_after_redaction_change(self):
        ctx = _dispatch_ctx()
        _record_required_coverage_event(
            ctx,
            step=1,
            tool_name="write_file",
            tool_args={"path": "/output/a.md", "content": "NEEDLE_XYZ" + "x" * 1000},
        )
        checks = {
            "schema_version": "required_checks_v1",
            "mode": "observe",
            "checks": [
                {
                    "check_id": "write.contains",
                    "when": {"always": True},
                    "expect": {
                        "event": "tool_call",
                        "tool": "write_file",
                        "args_contains": ["NEEDLE_XYZ"],
                    },
                }
            ],
        }

        summary = evaluate_required_coverage(checks, coverage_events=ctx.coverage_events, fixture_conditions={})

        self.assertEqual(summary["status"], "passed")
        self.assertEqual(summary["passed"][0]["check_id"], "write.contains")

    def test_sse_observed_args_do_not_contain_write_file_content(self):
        observed = _tool_args_for_observability(
            "write_file",
            {"path": "/output/a.md", "content": "NEEDLE_XYZ" + "x" * 1000},
        )

        self.assertNotIn("NEEDLE_XYZ", str(observed))


if __name__ == "__main__":
    unittest.main()
