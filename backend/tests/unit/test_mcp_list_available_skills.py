"""Tests for list_available_skills MCP tool — service layer, gate, and wrapper."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _make_row(skill_id, skill_name, display_name=None, display_description=None,
              clinical_intent=None, tags=None, updated_at="2026-01-01T00:00:00"):
    return {
        "skill_id": skill_id,
        "skill_name": skill_name,
        "updated_at": updated_at,
        "clinical_intent": clinical_intent,
        "display_name": display_name,
        "display_description": display_description,
        "tags": tags,
    }


# ─── Service layer: list_general_skills ──────────────────────────────


class TestListGeneralSkills(unittest.TestCase):

    @patch("app.services.general_task_service.fetch_all")
    def test_returns_expected_shape(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [
            _make_row("sk1", "pdf-extract", display_name="PDF Extractor",
                      display_description="Extract text", tags='["pdf"]'),
        ]
        result = list_general_skills(MagicMock())
        self.assertIn("items", result)
        self.assertIn("total", result)
        self.assertIn("offset", result)
        self.assertIn("limit", result)
        self.assertEqual(result["total"], 1)
        self.assertEqual(len(result["items"]), 1)
        item = result["items"][0]
        self.assertEqual(set(item.keys()), {"skill_id", "skill_name", "display_name", "description", "tags", "runtime_mode"})

    @patch("app.services.general_task_service.fetch_all")
    def test_list_query_rejects_invalid_pinned_versions(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = []
        list_general_skills(MagicMock(), user_id="user-1")

        sql = mock_fetch.call_args.args[1]
        self.assertIn("WHEN si.pin_version", sql)
        self.assertIn("THEN si.installed_version_id", sql)
        self.assertIn("NOT EXISTS", sql)
        self.assertIn("sv_pin.is_published = 1", sql)
        self.assertIn("sv_pin.runtime_status = 'ready'", sql)
        self.assertIn("AND sv.is_published = 1", sql)

    @patch("app.services.general_task_service.fetch_all")
    def test_empty_returns_empty(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = []
        result = list_general_skills(MagicMock())
        self.assertEqual(result["items"], [])
        self.assertEqual(result["total"], 0)

    @patch("app.services.general_task_service.fetch_all")
    def test_fallback_display_name(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [_make_row("sk1", "my-skill", display_name=None)]
        result = list_general_skills(MagicMock())
        self.assertEqual(result["items"][0]["display_name"], "my-skill")

    @patch("app.services.general_task_service.fetch_all")
    def test_fallback_description(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [
            _make_row("sk1", "s", display_description=None, clinical_intent="intent text"),
        ]
        result = list_general_skills(MagicMock())
        self.assertEqual(result["items"][0]["description"], "intent text")

    @patch("app.services.general_task_service.fetch_all")
    def test_tags_json_string_parsed(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [_make_row("sk1", "s", tags='["a", "b"]')]
        result = list_general_skills(MagicMock())
        self.assertEqual(result["items"][0]["tags"], ["a", "b"])

    @patch("app.services.general_task_service.fetch_all")
    def test_limit_caps_output(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [_make_row(f"sk{i}", f"s{i}") for i in range(100)]
        result = list_general_skills(MagicMock(), limit=10)
        self.assertEqual(len(result["items"]), 10)
        self.assertEqual(result["total"], 100)

    @patch("app.services.general_task_service.fetch_all")
    def test_limit_clamped_to_max(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [_make_row(f"sk{i}", f"s{i}") for i in range(300)]
        result = list_general_skills(MagicMock(), limit=9999)
        self.assertEqual(len(result["items"]), 200)  # _MAX_LIMIT
        self.assertEqual(result["limit"], 200)

    @patch("app.services.general_task_service.fetch_all")
    def test_offset_pagination(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [_make_row(f"sk{i}", f"skill-{i}") for i in range(5)]
        result = list_general_skills(MagicMock(), offset=2, limit=2)
        self.assertEqual(result["total"], 5)
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(result["items"][0]["skill_id"], "sk2")
        self.assertEqual(result["items"][1]["skill_id"], "sk3")
        self.assertEqual(result["offset"], 2)

    @patch("app.services.general_task_service.fetch_all")
    def test_query_filters_by_keyword(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [
            _make_row("sk-pdf", "pdf-extractor", display_description="Extract PDF text"),
            _make_row("sk-canvas", "canvas-design", display_description="Design posters"),
        ]
        result = list_general_skills(MagicMock(), query="pdf")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["skill_id"], "sk-pdf")

    @patch("app.services.general_task_service.fetch_all")
    def test_query_no_match_returns_empty(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [
            _make_row("sk1", "pdf-extractor"),
            _make_row("sk2", "canvas-design"),
        ]
        result = list_general_skills(MagicMock(), query="zzz_nonexistent")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["total"], 0)

    @patch("app.services.general_task_service.fetch_all")
    def test_sanitize_truncates_long_text(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        long_desc = "x" * 300
        mock_fetch.return_value = [_make_row("sk1", "s", display_description=long_desc)]
        result = list_general_skills(MagicMock())
        desc = result["items"][0]["description"]
        self.assertLessEqual(len(desc), 201)  # 200 + "…"
        self.assertTrue(desc.endswith("…"))

    @patch("app.services.general_task_service.fetch_all")
    def test_sanitize_strips_control_chars(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [
            _make_row("sk1", "s", display_description="hello\x00world\x08test"),
        ]
        result = list_general_skills(MagicMock())
        # Control chars stripped (not replaced with space), then whitespace normalized
        self.assertEqual(result["items"][0]["description"], "helloworldtest")
        self.assertNotIn("\x00", result["items"][0]["description"])
        self.assertNotIn("\x08", result["items"][0]["description"])

    @patch("app.services.general_task_service.fetch_all")
    def test_sanitize_normalizes_whitespace(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        mock_fetch.return_value = [
            _make_row("sk1", "s", display_description="line1\n\nline2\t\ttab"),
        ]
        result = list_general_skills(MagicMock())
        self.assertEqual(result["items"][0]["description"], "line1 line2 tab")

    @patch("app.services.general_task_service.fetch_all")
    def test_tags_capped_at_max(self, mock_fetch):
        from app.services.general_task_service import list_general_skills

        tags = [f"tag{i}" for i in range(20)]
        mock_fetch.return_value = [_make_row("sk1", "s", tags=tags)]
        result = list_general_skills(MagicMock())
        self.assertEqual(len(result["items"][0]["tags"]), 10)


# ─── Gate tests ──────────────────────────────────────────────────────


class TestToolGateListAvailableSkills(unittest.TestCase):

    def test_in_whitelist(self):
        from app.mcp.tool_gate import check_tool_gate
        result = check_tool_gate(tool_name="list_available_skills", role="member", source_skill="general-task")
        self.assertIsNone(result)

    def test_reviewer_allowed(self):
        from app.mcp.tool_gate import check_tool_gate
        result = check_tool_gate(tool_name="list_available_skills", role="admin", source_skill="general-task")
        self.assertIsNone(result)

    def test_viewer_blocked(self):
        from app.mcp.tool_gate import check_tool_gate
        result = check_tool_gate(tool_name="list_available_skills", role="viewer", source_skill="general-task")
        self.assertEqual(result, "FORBIDDEN")

    def test_wrong_source_skill_blocked(self):
        from app.mcp.tool_gate import check_tool_gate
        result = check_tool_gate(tool_name="list_available_skills", role="admin", source_skill="kb-search")
        self.assertEqual(result, "SKILL_TOOL_MISMATCH")

    def test_no_source_skill_blocked(self):
        from app.mcp.tool_gate import check_tool_gate
        result = check_tool_gate(tool_name="list_available_skills", role="admin", source_skill=None)
        self.assertEqual(result, "UNKNOWN_SOURCE_SKILL")


# ─── Wrapper integration ────────────────────────────────────────────


class TestWrapperIntegration(unittest.TestCase):

    @patch("app.mcp.tools.write_audit_log_safe")
    @patch("app.mcp.tools._get_conn")
    @patch("app.mcp.tools.check_tool_gate", return_value=None)
    @patch("app.mcp.tools.resolve_identity")
    @patch("app.services.general_task_service.list_general_skills",
           return_value={"items": [{"skill_id": "sk1", "skill_name": "t",
                                    "display_name": "T", "description": "d", "tags": []}],
                         "total": 1, "offset": 0, "limit": 50})
    def test_wrapper_success_returns_paginated_dict(self, mock_list, mock_resolve, mock_gate, mock_conn, mock_audit):
        from app.mcp.tools import mcp_tool_wrapper, mcp_meta_var
        from app.mcp.identity import McpIdentity

        mock_resolve.return_value = McpIdentity(
            binding_id="b1", im_platform="nanobot", im_user_id="gateway",
            platform_user_id="p1", role="member", display_name="Test",
            im_subject="nanobot:gateway",
        )
        mock_conn.return_value = MagicMock()

        mcp_meta_var.set({
            "im_platform": "nanobot", "im_user_id": "gateway",
            "source_skill": "general-task", "tool_name": "list_available_skills",
        })

        @mcp_tool_wrapper("list_available_skills")
        def test_tool(conn, identity, query="", limit=50, offset=0):
            from app.services.general_task_service import list_general_skills
            return list_general_skills(conn, query=query, limit=limit, offset=offset)

        result = asyncio.run(test_tool())
        self.assertIn("items", result)
        self.assertEqual(result["total"], 1)
        mock_audit.assert_called_once()

    def test_gate_consistency(self):
        from app.mcp.tool_gate import SOURCE_SKILL_MATRIX
        self.assertIn("list_available_skills", SOURCE_SKILL_MATRIX["general-task"])
        self.assertIn("run_general_task", SOURCE_SKILL_MATRIX["general-task"])

    def test_list_available_skills_does_not_default_anonymous_to_system(self):
        source = (Path(__file__).resolve().parents[2] / "app" / "mcp" / "tools.py").read_text(encoding="utf-8")
        start = source.index("def list_available_skills(")
        end = source.index('@mcp.tool(\n        name="upload_file"', start)
        block = source[start:end]
        self.assertIn("__mcp_anonymous__", block)
        self.assertNotIn('or "system"', block)


if __name__ == "__main__":
    unittest.main()
