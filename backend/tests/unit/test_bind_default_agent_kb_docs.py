from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from app.services.default_agent_constants import DEFAULT_AGENT_SKILL_ID  # noqa: E402
from scripts import bind_default_agent_kb_docs as script  # noqa: E402


class _Conn:
    def __init__(self) -> None:
        self.committed = False

    def commit(self) -> None:
        self.committed = True


class _ConnContext:
    def __init__(self, conn: _Conn) -> None:
        self.conn = conn

    def __enter__(self) -> _Conn:
        return self.conn

    def __exit__(self, *_args) -> None:
        return None


class TestBindDefaultAgentKbDocs(unittest.TestCase):
    def test_readiness_passes_with_builder_and_reports_global_manual_list(self) -> None:
        conn = _Conn()
        with patch.object(script, "list_skill_bindings", return_value=[
            {
                "binding_id": "b1",
                "doc_id": "doc-1",
                "doc_title": "PPI指南",
                "doc_type": "guideline",
                "version_label": "2024",
                "enabled": True,
                "priority": 0,
                "binding_role": "reference",
            }
        ]), patch.object(script, "build_search_skill_kb_runtime_tool", return_value=object()), patch.object(
            script,
            "fetch_all",
            return_value=[
                {
                    "doc_id": "doc-global",
                    "doc_title": "全局药典",
                    "doc_type": "reference",
                    "version_label": None,
                    "index_status": "success",
                    "is_searchable": True,
                }
            ],
        ):
            report = script._readiness(conn)

        self.assertTrue(report["readiness_passed"])
        self.assertTrue(report["builder_available"])
        self.assertEqual(report["bound_reference_docs"][0]["doc_id"], "doc-1")
        self.assertEqual(
            report["global_unbound_searchable_docs_requiring_manual_confirmation"][0]["doc_id"],
            "doc-global",
        )
        self.assertIn("global_searchable_docs_require_manual_confirmation", report["warnings"])

    def test_readiness_fails_when_builder_is_hidden(self) -> None:
        conn = _Conn()
        with patch.object(script, "list_skill_bindings", return_value=[]), patch.object(
            script, "build_search_skill_kb_runtime_tool", return_value=None
        ), patch.object(script, "fetch_all", return_value=[]):
            report = script._readiness(conn)

        self.assertFalse(report["readiness_passed"])
        self.assertIn("tool_runtime_search_skill_kb_no_readable_docs", report["warnings"])

    def test_bind_dry_run_does_not_write(self) -> None:
        conn = _Conn()
        with patch.object(script, "_validate_searchable_doc_ids", return_value=([
            {"doc_id": "doc-1", "doc_title": "PPI指南", "is_searchable": True}
        ], [])), patch.object(script, "list_skill_bindings", return_value=[]), patch.object(
            script, "bind_existing_doc"
        ) as mock_bind, patch.object(script, "_readiness", return_value={"readiness_passed": True}):
            report, code = script._bind(conn, ["doc-1"], dry_run=True)

        self.assertEqual(code, 0)
        self.assertEqual(report["operations"], [{"action": "would_bind", "doc_id": "doc-1"}])
        mock_bind.assert_not_called()

    def test_bind_invalid_doc_returns_exit_3(self) -> None:
        conn = _Conn()
        with patch.object(script, "_validate_searchable_doc_ids", return_value=([], ["missing-doc"])):
            report, code = script._bind(conn, ["missing-doc"], dry_run=False)

        self.assertEqual(code, 3)
        self.assertEqual(report["error"], "doc_not_found_or_not_searchable")
        self.assertEqual(report["invalid_doc_ids"], ["missing-doc"])

    def test_bind_existing_disabled_binding_reenables(self) -> None:
        conn = _Conn()
        with patch.object(script, "_validate_searchable_doc_ids", return_value=([
            {"doc_id": "doc-1", "doc_title": "PPI指南", "is_searchable": True}
        ], [])), patch.object(script, "list_skill_bindings", return_value=[
            {"binding_id": "b1", "doc_id": "doc-1", "enabled": False, "binding_role": "reference"}
        ]), patch.object(script, "update_binding") as mock_update, patch.object(
            script, "_readiness", return_value={"readiness_passed": True}
        ):
            report, code = script._bind(conn, ["doc-1"], dry_run=False)

        self.assertEqual(code, 0)
        mock_update.assert_called_once_with(conn, DEFAULT_AGENT_SKILL_ID, "b1", enabled=True)
        self.assertEqual(report["operations"], [{"action": "enabled", "doc_id": "doc-1"}])

    def test_unbind_deletes_existing_binding(self) -> None:
        conn = _Conn()
        with patch.object(script, "list_skill_bindings", return_value=[
            {"binding_id": "b1", "doc_id": "doc-1", "enabled": True, "binding_role": "reference"}
        ]), patch.object(script, "delete_binding") as mock_delete, patch.object(
            script, "_readiness", return_value={"readiness_passed": False}
        ):
            report, code = script._unbind(conn, ["doc-1"], dry_run=False)

        self.assertEqual(code, 2)
        mock_delete.assert_called_once_with(conn, DEFAULT_AGENT_SKILL_ID, "b1")
        self.assertEqual(report["operations"], [{"action": "unbound", "doc_id": "doc-1", "binding_id": "b1"}])

    def test_main_readiness_exit_code_2_when_not_ready(self) -> None:
        conn = _Conn()
        with patch.object(script, "get_conn", return_value=_ConnContext(conn)), patch.object(
            script, "_readiness", return_value={"readiness_passed": False}
        ), patch("builtins.print") as mock_print:
            code = script.main([])

        self.assertEqual(code, 2)
        self.assertFalse(conn.committed)
        mock_print.assert_called_once()

    def test_main_bind_commits_when_valid(self) -> None:
        conn = _Conn()
        with patch.object(script, "get_conn", return_value=_ConnContext(conn)), patch.object(
            script, "_bind", return_value=({"readiness": {"readiness_passed": True}}, 0)
        ), patch("builtins.print"):
            code = script.main(["--bind", "doc-1"])

        self.assertEqual(code, 0)
        self.assertTrue(conn.committed)


if __name__ == "__main__":
    unittest.main()
