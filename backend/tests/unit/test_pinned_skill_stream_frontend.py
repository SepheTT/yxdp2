"""Replay a captured synthetic pinned run through the real SDK and ChatView DOM."""
from tests.support import test_env  # noqa: F401
import os
from pathlib import Path
import shutil
import subprocess
import unittest


class PinnedSkillStreamFrontendTests(unittest.TestCase):
    def run_frontend(self, script):
        root = Path(__file__).resolve().parents[3]
        node = shutil.which("node")
        self.assertTrue(node, "Node is required; this acceptance cannot skip")
        result = subprocess.run(
            [node, "node_modules/tsx/dist/cli.mjs", script],
            cwd=root / "frontend", env={**os.environ, "NODE_OPTIONS": ""},
            capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_captured_stream_dom_and_accepted_attachment_cleanup(self):
        self.run_frontend("src/components/chat/ChatView.pinned-stream.dom.test.tsx")

    def test_parent_run_progress_ignores_child_tool_outcomes(self):
        self.run_frontend("src/lib/run-progress.test.ts")


class UploadedFileOutcomeTests(unittest.TestCase):
    def reader(self, files):
        from app.services.general_task_service import _build_uploaded_file_tools
        return _build_uploaded_file_tools(object(), files)[1]["read_uploaded_file"]

    def test_non_pdf_success_has_ok_and_only_reads_authorized_file(self):
        import json
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from app.services import general_task_service as tasks
        with TemporaryDirectory() as root:
            path = Path(root) / "synthetic.txt"
            path.write_text("合成材料，仅用于软件验证")
            read = self.reader([dict(file_id="synthetic", original_name=path.name, stored_path=str(path))])
            with patch.object(tasks, "fetch_one", return_value=None):
                result = json.loads(read({"file_id": "synthetic"}))
                self.assertIs(result["ok"], True)
                self.assertEqual(result["content"], path.read_text())
                denied = json.loads(read({"file_id": "another-user-file"}))
                self.assertIn("error", denied)
                self.assertFalse(denied.get("ok"))

    def test_pdf_stored_context_success_has_ok(self):
        import json
        from unittest.mock import patch
        from app.services import general_task_service as tasks
        read = self.reader([dict(file_id="synthetic-pdf", original_name="synthetic.pdf")])
        with patch.object(tasks, "fetch_one", side_effect=[None, {"inline_context": "合成 PDF 已存文本"}]):
            result = json.loads(read({"file_id": "synthetic-pdf"}))
        self.assertIs(result["ok"], True)
        self.assertEqual(result["source"], "inline_stored")
        self.assertEqual(result["content"], "合成 PDF 已存文本")

    def test_active_parsed_chunks_success_has_ok_and_keeps_16000_limit(self):
        import json
        from unittest.mock import patch
        from app.services import general_task_service as tasks
        read = self.reader([dict(file_id="synthetic-kb", original_name="synthetic.txt")])
        with patch.object(tasks, "fetch_one", side_effect=[{"doc_id": "synthetic-doc", "is_searchable": True}, {"cnt": 1}]), patch.object(tasks, "fetch_all", return_value=[{"chunk_order": 0, "chunk_text": "合" * 16001}]), patch("app.services.document_table_page_safety_service.read_degraded_safe_text", return_value={"state": "normal"}), patch("app.services.document_version_scope_service.active_version_predicate", return_value="TRUE"):
            result = json.loads(read({"file_id": "synthetic-kb"}))
        self.assertIs(result["ok"], True)
        self.assertEqual(result["source"], "kb_parsed")
        self.assertEqual(len(result["content"]), 16000)
        self.assertIs(result["truncated"], True)
