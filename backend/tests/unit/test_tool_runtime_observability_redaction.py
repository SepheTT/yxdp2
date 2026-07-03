from __future__ import annotations

import sys
import unittest
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.deep_agent_tool_runtime_service import (  # noqa: E402
    _record_required_coverage_event,
    _tool_args_for_observability,
    _tool_result_preview_json,
)
from app.services.tool_runtime.file_tools import (  # noqa: E402
    QUERY_SQLITE_READONLY_TOOL_NAME,
    redact_file_tool_args,
)
from app.services.tool_runtime.registry import RuntimeToolSet  # noqa: E402
from app.services.tool_runtime.required_coverage import evaluate_required_coverage  # noqa: E402
from app.services.tool_runtime.search_skill_kb_tool import redact_search_skill_kb_trace_payload  # noqa: E402
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext  # noqa: E402
from app.services.tool_runtime.sandbox_tool_redaction import (  # noqa: E402
    redact_execute_command_args,
    redact_write_file_args,
)


def _dispatch_ctx() -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy={},
        version_meta={},
    )


def _observability_tool_set() -> RuntimeToolSet:
    return RuntimeToolSet(
        schemas=[],
        executors={},
        redact_args_table={
            "write_file": redact_write_file_args,
            "execute_command": redact_execute_command_args,
            QUERY_SQLITE_READONLY_TOOL_NAME: lambda args: redact_file_tool_args(
                QUERY_SQLITE_READONLY_TOOL_NAME,
                args,
            ),
        },
    )


def _result_preview_tool_set() -> RuntimeToolSet:
    return RuntimeToolSet(
        schemas=[],
        executors={},
        redact_result_table={
            "search_skill_kb": redact_search_skill_kb_trace_payload,
        },
    )


class TestToolRuntimeObservabilityRedaction(unittest.TestCase):
    def test_write_file_observability_args_redact_content(self):
        args = {"path": "/output/report.md", "content": "NEEDLE_XYZ" + "x" * 1000, "append": False}

        observed = _tool_args_for_observability(_observability_tool_set(), "write_file", args)

        self.assertEqual(observed["path"], "/output/report.md")
        self.assertEqual(observed["append"], False)
        self.assertEqual(observed["content"], {"chars": len(args["content"])})
        self.assertNotIn("NEEDLE_XYZ", str(observed))
        self.assertIs(args["content"].startswith("NEEDLE_XYZ"), True)

    def test_execute_command_observability_args_truncate_long_command(self):
        command = "python /skill/scripts/tool.py " + "x" * 700

        observed = _tool_args_for_observability(
            _observability_tool_set(),
            "execute_command",
            {"command": command, "timeout": 30},
        )

        self.assertLessEqual(len(observed["command"]), 500)
        self.assertEqual(observed["command_chars"], len(command))
        self.assertIs(observed["command_truncated"], True)
        self.assertEqual(observed["timeout"], 30)

    def test_sqlite_observability_args_truncate_long_sql(self):
        sql = "SELECT * FROM medication WHERE note LIKE '%" + ("x" * 400) + "%'"

        observed = _tool_args_for_observability(
            _observability_tool_set(),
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
            _observability_tool_set(),
            "write_file",
            {"path": "/output/a.md", "content": "NEEDLE_XYZ" + "x" * 1000},
        )

        self.assertNotIn("NEEDLE_XYZ", str(observed))

    def test_search_skill_kb_trace_payload_redacts_content_only(self):
        payload = {
            "ok": True,
            "total": 1,
            "results": [
                {
                    "doc_title": "PPI 用药指南",
                    "page_no": 3,
                    "content": "SEARCH_NEEDLE" + "x" * 120,
                    "score": 0.9876,
                    "evidence_token_id": "evtok_1",
                }
            ],
        }

        redacted = redact_search_skill_kb_trace_payload(payload)

        self.assertEqual(redacted["total"], 1)
        self.assertEqual(redacted["results"][0]["doc_title"], "PPI 用药指南")
        self.assertEqual(redacted["results"][0]["page_no"], 3)
        self.assertEqual(redacted["results"][0]["score"], 0.9876)
        self.assertEqual(redacted["results"][0]["evidence_token_id"], "evtok_1")
        self.assertEqual(redacted["results"][0]["content"], {"chars": len(payload["results"][0]["content"])})
        self.assertNotIn("SEARCH_NEEDLE", json.dumps(redacted, ensure_ascii=False))

    def test_search_skill_kb_trace_preview_dispatch_redacts_content(self):
        payload = {
            "ok": True,
            "total": 1,
            "results": [{"doc_title": "Long title", "page_no": 1, "content": "SEARCH_NEEDLE", "score": 1.0}],
        }

        preview = _tool_result_preview_json(_result_preview_tool_set(), "search_skill_kb", payload)

        self.assertIn("Long title", preview)
        self.assertNotIn("SEARCH_NEEDLE", preview)


if __name__ == "__main__":
    unittest.main()
