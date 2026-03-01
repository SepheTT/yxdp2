"""MCP Tool Gate tests — AC 1,3,4,6,7,8,9 + AC25 (ok/forbidden/error audit)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.mcp.tool_gate import check_tool_gate


class TestToolGate(unittest.TestCase):
    """AC 1,3,4,6,7,8,9: tool gate logic."""

    # AC 1: shell not in whitelist → FORBIDDEN
    def test_ac1_shell_blocked(self):
        result = check_tool_gate(tool_name="shell", role="admin", source_skill="review-assistant")
        self.assertEqual(result, "FORBIDDEN")

    # AC 3: viewer calling create_review → FORBIDDEN (role gate)
    def test_ac3_viewer_create_review_forbidden(self):
        result = check_tool_gate(tool_name="create_review", role="viewer", source_skill="review-assistant")
        self.assertEqual(result, "FORBIDDEN")

    # AC 4: reviewer calling create_review → pass
    def test_ac4_reviewer_create_review_pass(self):
        result = check_tool_gate(tool_name="create_review", role="reviewer", source_skill="review-assistant")
        self.assertIsNone(result)

    # AC 6: unknown source skill → UNKNOWN_SOURCE_SKILL
    def test_ac6_unknown_source_skill(self):
        result = check_tool_gate(tool_name="search_kb", role="reviewer", source_skill="unknown-skill")
        self.assertEqual(result, "UNKNOWN_SOURCE_SKILL")

    # AC 7: missing source skill (None) → UNKNOWN_SOURCE_SKILL
    def test_ac7_missing_source_skill(self):
        result = check_tool_gate(tool_name="search_kb", role="reviewer", source_skill=None)
        self.assertEqual(result, "UNKNOWN_SOURCE_SKILL")

    # AC 8: kb-search calling create_review → SKILL_TOOL_MISMATCH
    def test_ac8_kb_search_create_review_mismatch(self):
        result = check_tool_gate(tool_name="create_review", role="reviewer", source_skill="kb-search")
        self.assertEqual(result, "SKILL_TOOL_MISMATCH")

    # AC 9: general-task calling get_review_report → SKILL_TOOL_MISMATCH
    def test_ac9_general_task_get_review_report_mismatch(self):
        result = check_tool_gate(tool_name="get_review_report", role="reviewer", source_skill="general-task")
        self.assertEqual(result, "SKILL_TOOL_MISMATCH")

    # Additional: admin role passes all valid combinations
    def test_admin_search_kb_pass(self):
        result = check_tool_gate(tool_name="search_kb", role="admin", source_skill="kb-search")
        self.assertIsNone(result)

    # Additional: review-assistant can access list_reviews
    def test_review_assistant_list_reviews_pass(self):
        result = check_tool_gate(tool_name="list_reviews", role="viewer", source_skill="review-assistant")
        self.assertIsNone(result)

    # Additional: list_skills not in whitelist → FORBIDDEN
    def test_list_skills_not_in_whitelist(self):
        result = check_tool_gate(tool_name="list_skills", role="admin", source_skill="review-assistant")
        self.assertEqual(result, "FORBIDDEN")

    # Additional: empty string source skill → UNKNOWN_SOURCE_SKILL
    def test_empty_source_skill(self):
        result = check_tool_gate(tool_name="search_kb", role="reviewer", source_skill="")
        self.assertEqual(result, "UNKNOWN_SOURCE_SKILL")


if __name__ == "__main__":
    unittest.main()
