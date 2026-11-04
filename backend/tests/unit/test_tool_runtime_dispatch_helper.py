from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


class FakeSandboxSession:
    def __init__(self):
        self.files: dict[str, str] = {
            "/skill/template.html": "<html>",
            "/work/input.txt": "hello world",
        }
        self.last_stdout_was_truncated = False
        self.offloaded: list[str] = []

    def read_text_file(self, path: str, max_chars: int = 12000, offset: int = 0):
        if path not in self.files:
            return False, "not found"
        content = self.files[path]
        return True, content[offset:offset + max_chars]

    def write_text_file(self, path: str, content: str, append: bool = False):
        if append:
            self.files[path] = self.files.get(path, "") + content
        else:
            self.files[path] = content
        return True, ""

    def list_directory(self, path: str, *, recursive: bool = False, max_entries: int = 200):
        prefix = path.rstrip("/") + "/"
        entries = []
        for file_path in sorted(self.files):
            if not file_path.startswith(prefix):
                continue
            rel = file_path[len(prefix):]
            if not recursive and "/" in rel:
                continue
            entries.append({"type": "file", "name": Path(file_path).name, "path": rel})
            if len(entries) >= max_entries:
                break
        return True, entries, ""

    def execute_command(self, command: str, timeout: int = 30):
        return 0, "command stdout", ""

    def offload_last_stdout(self, path: str) -> bool:
        self.offloaded.append(path)
        self.files[path] = "command stdout"
        return True

    def _do_offload(self, content: str, path: str) -> bool:
        self.offloaded.append(path)
        self.files[path] = content
        return True


class _ResultMutatingSession(FakeSandboxSession):
    """execute_command mutates /work/result_main.json so the prevalidation
    pre/post-snapshot diff branch is actually exercised."""

    def __init__(self, new_content: str):
        super().__init__()
        self.files["/work/result_main.json"] = '{"old": 1}'
        self._new_content = new_content

    def execute_command(self, command: str, timeout: int = 30):
        self.files["/work/result_main.json"] = self._new_content
        return 0, "command stdout", ""


class _OutputResultMutatingSession(FakeSandboxSession):
    def __init__(self, new_content: str):
        super().__init__()
        self._new_content = new_content

    def execute_command(self, command: str, timeout: int = 30):
        self.files["/output/result.json"] = self._new_content
        return 0, "command stdout", ""


def _dispatch_ctx(
    *,
    session: FakeSandboxSession | None = None,
    strategy: dict | None = None,
    version_meta: dict | None = None,
    yibao_runtime_active: bool = False,
) -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=session or FakeSandboxSession(),
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy=strategy or {},
        version_meta=version_meta or {},
        yibao_runtime_active=yibao_runtime_active,
    )


def _evidence_ledger() -> tuple[EvidenceTokenLedger, str]:
    ledger = EvidenceTokenLedger(run_id="run-1")
    token = ledger.mint(
        tool_name="search_skill_kb",
        query="ppi",
        result_index=0,
        doc_title="指南A",
        page_no=1,
        quote_text="平台引用",
    )
    return ledger, token.token_id


class TestToolRuntimeDispatchHelper(unittest.TestCase):
    def test_read_file_success(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        ctx = _dispatch_ctx()
        result = _dispatch_sandbox_tool(
            "read_file",
            {"path": "/work/input.txt", "offset": 6, "max_chars": 5},
            dispatch_ctx=ctx,
        )

        self.assertTrue(result.payload["ok"])
        self.assertEqual(result.payload["content"], "world")
        self.assertFalse(result.blocked_after_bootstrap)

    def test_constrained_html_blocks_skill_reads_after_bootstrap(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        ctx = _dispatch_ctx(
            strategy={"constrained_html_mode": True, "minimum_output_writes": 2},
        )
        ctx.counters.auto_bootstrap_written = True
        ctx.counters.html_output_write_count = 1

        result = _dispatch_sandbox_tool(
            "read_file",
            {"path": "/skill/template.html"},
            dispatch_ctx=ctx,
        )

        self.assertFalse(result.payload["ok"])
        self.assertTrue(result.blocked_after_bootstrap)
        self.assertIn("tool_runtime_constrained_html_blocked_skill_read_after_bootstrap", ctx.warnings)

    def test_yibao_final_artifact_write_is_blocked(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        ctx = _dispatch_ctx(yibao_runtime_active=True)

        result = _dispatch_sandbox_tool(
            "write_file",
            {"path": "/output/yibao_appeal_result.json", "content": "{}"},
            dispatch_ctx=ctx,
        )

        self.assertFalse(result.payload["ok"])
        self.assertTrue(result.payload["blocked"])
        self.assertIn("tool_runtime_yibao_final_artifact_write_blocked", ctx.warnings)

    def test_execute_command_stdout_offload_uses_shared_counter_step(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        session = FakeSandboxSession()
        session.last_stdout_was_truncated = True
        session._last_raw_stdout = 'x' * 16001
        ctx = _dispatch_ctx(session=session)
        ctx.counters.tool_calls_executed = 7

        result = _dispatch_sandbox_tool(
            "execute_command",
            {"command": "echo hi", "cwd": "/work", "timeout_seconds": 60},
            dispatch_ctx=ctx,
        )

        self.assertTrue(result.payload["ok"])
        self.assertEqual(result.payload["stdout_offload_path"], "/work/tool_runtime_step_7_stdout.txt")
        self.assertEqual(session.offloaded, ["/work/tool_runtime_step_7_stdout.txt"])

    def test_yibao_assemble_execute_command_is_blocked(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        ctx = _dispatch_ctx(yibao_runtime_active=True)
        result = _dispatch_sandbox_tool(
            "execute_command",
            {"command": "python3 /skill/scripts/assemble_self_audit_report.py", "cwd": "/work"},
            dispatch_ctx=ctx,
        )

        self.assertFalse(result.payload["ok"])
        self.assertTrue(result.payload["blocked"])
        self.assertIn("tool_runtime_yibao_agent_assemble_blocked", ctx.warnings)

    def test_legacy_assemble_report_blocked_when_contract_active(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        ctx = _dispatch_ctx(version_meta={"prewarmed_work_files": ["/work/facts_contract_summary.json"]})
        result = _dispatch_sandbox_tool(
            "execute_command",
            {"command": "python3 assemble_report.py", "cwd": "/work"},
            dispatch_ctx=ctx,
        )

        self.assertFalse(result.payload["ok"])
        self.assertTrue(result.payload["blocked"])
        self.assertIn("tool_runtime_legacy_assemble_report_blocked", ctx.warnings)

    def test_legacy_scan_structure_blocked_when_contract_active(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        ctx = _dispatch_ctx(version_meta={"prewarmed_work_files": ["/work/facts_contract_summary.json"]})
        result = _dispatch_sandbox_tool(
            "execute_command",
            {"command": "python3 scan_structure.py", "cwd": "/work"},
            dispatch_ctx=ctx,
        )

        self.assertFalse(result.payload["ok"])
        self.assertTrue(result.payload["blocked"])
        self.assertIn("tool_runtime_legacy_scan_structure_blocked", ctx.warnings)

    def test_execute_command_invalid_result_json_fails_with_warning(self):
        from app.services import deep_agent_tool_runtime_service as da

        session = _ResultMutatingSession('{"new": 2}')
        ctx = _dispatch_ctx(
            session=session,
            version_meta={"prewarmed_work_files": ["/work/facts_contract_summary.json"]},
        )
        with patch.object(
            da,
            "_prevalidate_result_json_write",
            return_value=(False, {"error": "bad contract", "fatal_errors": [{"k": 1}]}),
        ) as mock_pv:
            result = da._dispatch_sandbox_tool(
                "execute_command",
                {"command": "python3 gen.py", "cwd": "/work"},
                dispatch_ctx=ctx,
            )

        mock_pv.assert_called()  # the prevalidation branch was actually reached
        self.assertEqual(mock_pv.call_args.kwargs["path"], "/work/result_main.json")
        self.assertFalse(result.payload["ok"])
        self.assertTrue(result.payload["result_json_invalid"])
        self.assertIn("tool_runtime_execute_command_result_json_invalid", ctx.warnings)

    def test_execute_command_valid_result_json_passes(self):
        from app.services import deep_agent_tool_runtime_service as da

        session = _ResultMutatingSession('{"new": 2}')
        ctx = _dispatch_ctx(
            session=session,
            version_meta={"prewarmed_work_files": ["/work/facts_contract_summary.json"]},
        )
        with patch.object(da, "_prevalidate_result_json_write", return_value=(True, {})) as mock_pv:
            result = da._dispatch_sandbox_tool(
                "execute_command",
                {"command": "python3 gen.py", "cwd": "/work"},
                dispatch_ctx=ctx,
            )

        mock_pv.assert_called()
        self.assertTrue(result.payload["ok"])
        self.assertNotIn("result_json_invalid", result.payload)
        self.assertNotIn("tool_runtime_execute_command_result_json_invalid", ctx.warnings)

    def test_write_file_append_appends_content(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        session = FakeSandboxSession()
        ctx = _dispatch_ctx(session=session)
        _dispatch_sandbox_tool(
            "write_file", {"path": "/work/out.txt", "content": "AA", "append": True}, dispatch_ctx=ctx
        )
        result = _dispatch_sandbox_tool(
            "write_file", {"path": "/work/out.txt", "content": "BB", "append": True}, dispatch_ctx=ctx
        )

        self.assertTrue(result.payload["ok"])
        self.assertTrue(result.payload["append"])
        self.assertEqual(session.files["/work/out.txt"], "AABB")

    def test_write_file_overwrite_false_on_existing_fails(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        session = FakeSandboxSession()  # already contains /work/input.txt
        ctx = _dispatch_ctx(session=session)
        result = _dispatch_sandbox_tool(
            "write_file",
            {"path": "/work/input.txt", "content": "X", "overwrite": False},
            dispatch_ctx=ctx,
        )

        self.assertFalse(result.payload["ok"])
        self.assertIn("overwrite=false", result.payload["error"])

    def test_evidence_contract_blocks_result_json_token_with_agent_quote_on_write(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        ledger, token_id = _evidence_ledger()
        ctx = _dispatch_ctx()
        ctx.evidence_ledger = ledger
        content = '{"evidence": [{"evidence_token_id": "%s", "quote_text": "agent quote"}]}' % token_id

        result = _dispatch_sandbox_tool(
            "write_file",
            {"path": "/output/result.json", "content": content},
            dispatch_ctx=ctx,
        )

        self.assertFalse(result.payload["ok"])
        self.assertTrue(result.payload["evidence_contract_invalid"])
        self.assertIn("token_with_agent_source_fields", result.payload["error"])
        self.assertNotIn("/output/result.json", ctx.session.files)

    def test_execute_command_marks_output_result_json_evidence_contract_invalid(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        ledger, token_id = _evidence_ledger()
        ctx = _dispatch_ctx(
            session=_OutputResultMutatingSession(
                '{"evidence": [{"evidence_token_id": "%s", "doc_title": "agent doc"}]}' % token_id
            )
        )
        ctx.evidence_ledger = ledger

        result = _dispatch_sandbox_tool(
            "execute_command",
            {"command": "python3 write_result.py"},
            dispatch_ctx=ctx,
        )

        self.assertFalse(result.payload["ok"])
        self.assertTrue(result.payload["evidence_contract_invalid"])
        self.assertIn("evidence token", result.payload["error"])
        self.assertIn("tool_runtime_execute_command_evidence_contract_invalid", ctx.warnings)

    def test_list_files_returns_entries_and_respects_max_entries(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        session = FakeSandboxSession()
        session.files.update({"/work/a.txt": "1", "/work/b.txt": "2", "/work/c.txt": "3"})
        ctx = _dispatch_ctx(session=session)

        full = _dispatch_sandbox_tool("list_files", {"path": "/work"}, dispatch_ctx=ctx)
        self.assertTrue(full.payload["ok"])
        self.assertGreaterEqual(len(full.payload["entries"]), 3)

        limited = _dispatch_sandbox_tool("list_files", {"path": "/work", "max_entries": 1}, dispatch_ctx=ctx)
        self.assertEqual(len(limited.payload["entries"]), 1)


if __name__ == "__main__":
    unittest.main()
