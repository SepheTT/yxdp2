from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class FakeSession:
    def __init__(self):
        self.files: dict[str, str] = {}

    def write_text_file(self, path: str, content: str, append: bool = False):
        self.files[path] = self.files.get(path, "") + content if append else content
        return True, ""


class FakeDispatchContext:
    def __init__(self):
        self.session = FakeSession()
        self.events: list[dict] = []
        self.rich_document_drafts = {}
        self.rich_document_primary_started = False
        self.rich_document_primary_published = False
        self.current_tool_call_id = "call-live-doc"
        self.run_id = "run-live-doc"
        self.version_meta = {}

    def require_session(self, _reason: str):
        return self.session

    def emit_transient(self, event: dict):
        self.events.append(event)


class TestRichDocumentDraftTool(unittest.TestCase):
    def test_start_append_finish_emits_transient_delta_and_writes_files(self):
        from app.services.tool_runtime.rich_document_draft_tools import (
            UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME,
            build_rich_document_draft_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_document_draft_tool_catalog()[UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME].build_executor(None, ctx)

        started = executor({
            "action": "start",
            "title": "用药分析报告",
            "output_path": "/output/report.md",
        }).payload
        self.assertTrue(started["ok"])
        draft_id = started["draft_id"]

        secret = "SECRET_DRAFT_BODY"
        appended = executor({
            "action": "append",
            "draft_id": draft_id,
            "markdown_delta": f"# 标题\n\n{secret}",
        }).payload
        self.assertTrue(appended["ok"])
        self.assertEqual(appended["seq"], 1)

        finished = executor({"action": "finish", "draft_id": draft_id}).payload
        self.assertTrue(finished["ok"])
        self.assertEqual(ctx.session.files["/output/report.md"], f"# 标题\n\n{secret}")
        manifest = json.loads(ctx.session.files["/output/artifact_manifest.json"])
        self.assertEqual(manifest["producer"], "default_agent")
        self.assertEqual(manifest["artifacts"][0]["renderer"], "document.v1")

        self.assertEqual([event["phase"] for event in ctx.events], ["start", "delta"])
        self.assertEqual(ctx.events[0]["canAutoOpen"], True)
        self.assertEqual(ctx.events[1]["appendMarkdown"], f"# 标题\n\n{secret}")

    def test_start_uses_outer_default_agent_tool_call_id_for_preview_id(self):
        from app.services.tool_runtime.rich_document_draft_tools import (
            UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME,
            build_document_preview_id,
            build_rich_document_draft_tool_catalog,
        )

        ctx = FakeDispatchContext()
        ctx.current_tool_call_id = "inner-update-call"
        ctx.version_meta = {"default_agent_chat_tool_call_id": "default-agent-session-7"}
        executor = build_rich_document_draft_tool_catalog()[UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME].build_executor(None, ctx)

        started = executor({
            "action": "start",
            "title": "用药分析报告",
            "output_path": "/output/report.md",
        }).payload

        expected = build_document_preview_id(
            tool_call_id="default-agent-session-7",
            run_id=ctx.run_id,
            output_path="report.md",
        )
        self.assertEqual(started["preview_id"], expected)
        self.assertEqual(ctx.events[0]["toolCallId"], "default-agent-session-7")

    def test_rejects_second_primary_document(self):
        from app.services.tool_runtime.rich_document_draft_tools import (
            UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME,
            build_rich_document_draft_tool_catalog,
        )

        ctx = FakeDispatchContext()
        executor = build_rich_document_draft_tool_catalog()[UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME].build_executor(None, ctx)
        self.assertTrue(executor({
            "action": "start",
            "title": "报告",
            "output_path": "/output/report.md",
        }).payload["ok"])
        second = executor({
            "action": "start",
            "title": "另一份报告",
            "output_path": "/output/other.md",
        }).payload
        self.assertFalse(second["ok"])
        self.assertEqual(second["error"], "primary_rich_artifact_already_started")

    def test_redaction_hides_markdown_delta(self):
        from app.services.tool_runtime.rich_document_draft_tools import redact_update_rich_document_draft_args

        secret = "SECRET_DRAFT_BODY"
        redacted = redact_update_rich_document_draft_args({
            "action": "append",
            "draft_id": "draft-1",
            "markdown_delta": secret,
        })
        self.assertEqual(redacted["markdown_delta"], {"chars": len(secret)})
        self.assertNotIn(secret, json.dumps(redacted, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
