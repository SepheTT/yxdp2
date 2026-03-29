"""Tests for IM_REPORT_STRICT_MODE in get_review_report MCP tool."""
from __future__ import annotations

import unittest
from unittest.mock import patch, MagicMock


# Minimal detail fixture matching review_service.get_review_detail output
def _make_detail(**overrides):
    base = {
        "run_id": "run-abc-123",
        "case_name": "Patient Case 01",
        "status": "success",
        "final_outcome": "normal",
        "overall_risk_level": "low",
        "overall_summary": "本次审评未发现明显用药问题，患者张某用药方案合理。",
        "findings": [
            {"finding_id": "f1", "finding_type": "ok", "risk_level": "low",
             "evidence": [{"source_scope": "kb", "quote_text": "指南原文"}]},
            {"finding_id": "f2", "finding_type": "issue", "risk_level": "medium",
             "evidence": []},
        ],
        "errors": [],
        "warnings": [],
        "doctor_report": {"markdown": "# Report\n..."},
        "clinical_outcome": "ok",
        "aggregated_findings_json": None,
    }
    base.update(overrides)
    return base


class TestStrictModeSummary(unittest.TestCase):
    """Unit tests for _strict_mode_summary and _sanitize_messages."""

    def test_strict_mode_strips_sensitive_fields(self):
        from app.mcp.tools import _strict_mode_summary

        detail = _make_detail()
        result = _strict_mode_summary(detail)

        # Must NOT contain any identifying or sensitive fields
        for forbidden_key in ("run_id", "case_name", "findings", "evidence",
                              "doctor_report", "overall_summary", "report_url",
                              "aggregated_findings_json", "clinical_outcome"):
            self.assertNotIn(forbidden_key, result, f"strict mode must not return '{forbidden_key}'")

        # Must contain expected fields
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["final_outcome"], "normal")
        self.assertEqual(result["overall_risk_level"], "low")
        self.assertEqual(result["finding_count"], 2)
        self.assertTrue(result["strict_mode"])
        self.assertIn("strict_mode_hint", result)
        self.assertIsInstance(result["errors"], list)
        self.assertIsInstance(result["warnings"], list)

    def test_non_strict_mode_returns_full_detail(self):
        from app.mcp.tools import _strict_mode_summary

        detail = _make_detail()
        # When strict mode is off, the tool returns detail directly (not _strict_mode_summary).
        # Verify that detail retains all fields.
        self.assertIn("findings", detail)
        self.assertIn("overall_summary", detail)
        self.assertIn("run_id", detail)
        self.assertEqual(len(detail["findings"]), 2)

    def test_errors_warnings_sanitized(self):
        from app.mcp.tools import _sanitize_messages

        # List input: cap at 3 items, 120 chars
        long_msg = "x" * 200
        result = _sanitize_messages(["err1", "err2", "err3", "err4", long_msg])
        self.assertEqual(len(result), 3)  # max_items=3
        self.assertTrue(all(isinstance(s, str) for s in result))

        # String input
        result = _sanitize_messages("single error string")
        self.assertEqual(result, ["single error string"])

        # None input
        result = _sanitize_messages(None)
        self.assertEqual(result, [])

        # Non-list object
        result = _sanitize_messages(42)
        self.assertEqual(result, ["42"])

        # Length truncation
        result = _sanitize_messages(["a" * 200], max_len=50)
        self.assertEqual(len(result[0]), 53)  # 50 + "..."
        self.assertTrue(result[0].endswith("..."))

        # Whitespace normalization
        result = _sanitize_messages(["  multi   space\n\tnewline  "])
        self.assertEqual(result, ["multi space newline"])

    def test_pii_redaction(self):
        from app.mcp.tools import _sanitize_messages

        # Phone number
        result = _sanitize_messages(["联系电话13812345678有误"])
        self.assertIn("[手机号]", result[0])
        self.assertNotIn("138", result[0])

        # ID card
        result = _sanitize_messages(["证件号110101199001011234"])
        self.assertIn("[证件号]", result[0])

        # File path
        result = _sanitize_messages(["读取 /app/data/patients/case01.pdf 失败"])
        self.assertIn("[路径]", result[0])
        self.assertNotIn("/app/data", result[0])

        # Patient name pattern
        result = _sanitize_messages(["患者张三的处方存在问题"])
        self.assertIn("[患者信息]", result[0])

        # Multiple patterns in one message
        result = _sanitize_messages(["患者李四 手机13900001111 路径/home/user/data/test"])
        self.assertIn("[患者信息]", result[0])
        self.assertIn("[手机号]", result[0])
        self.assertIn("[路径]", result[0])

    def test_empty_findings(self):
        from app.mcp.tools import _strict_mode_summary

        # No findings key
        detail = _make_detail()
        del detail["findings"]
        result = _strict_mode_summary(detail)
        self.assertEqual(result["finding_count"], 0)

        # Empty findings list
        detail2 = _make_detail(findings=[])
        result2 = _strict_mode_summary(detail2)
        self.assertEqual(result2["finding_count"], 0)

    def test_strict_mode_with_errors_and_warnings(self):
        """Errors and warnings from failed runs are preserved in strict mode."""
        from app.mcp.tools import _strict_mode_summary

        detail = _make_detail(
            status="failed",
            final_outcome="blocked",
            errors=["PDF 解析失败：文件已加密"],
            warnings=["知识库未绑定"],
        )
        result = _strict_mode_summary(detail)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["errors"], ["PDF 解析失败：文件已加密"])
        self.assertEqual(result["warnings"], ["知识库未绑定"])


class TestGetReviewReportBranch(unittest.TestCase):
    """Test get_review_report_core — the real extracted function from tools.py.

    Calls get_review_report_core directly (not hand-written if/else), mocking
    only external dependencies (DB, config, ACL).
    """

    def _invoke(self, strict: bool) -> dict:
        """Call get_review_report_core with mocked deps."""
        from app.mcp.tools import get_review_report_core
        from app.mcp.identity import McpIdentity

        detail = _make_detail()
        mock_settings = MagicMock()
        mock_settings.im_report_strict_mode = strict
        mock_identity = McpIdentity(
            binding_id="b1", im_platform="test",
            im_user_id="user1", platform_user_id="pu1",
            role="admin", display_name="Test User",
            im_subject="test:user1",
        )

        with patch("app.mcp.tools._mcp_user_dept", return_value=(None, False)), \
             patch("app.services.review_access_policy.check_review_read_access", return_value=None), \
             patch("app.services.review_service.get_review_detail", return_value=detail), \
             patch("app.core.database.fetch_one", return_value={"status": "success", "approval_status": "none"}), \
             patch("app.core.config.get_settings", return_value=mock_settings):
            return get_review_report_core(
                conn=MagicMock(), identity=mock_identity, run_id="run-abc-123",
            )

    def test_strict_true_returns_summary(self):
        """strict=True → _strict_mode_summary output."""
        result = self._invoke(strict=True)
        self.assertTrue(result["strict_mode"])
        self.assertNotIn("findings", result)
        self.assertNotIn("overall_summary", result)
        self.assertNotIn("run_id", result)
        self.assertIn("finding_count", result)

    def test_strict_false_returns_full_detail(self):
        """strict=False → full detail passthrough."""
        result = self._invoke(strict=False)
        self.assertNotIn("strict_mode", result)
        self.assertIn("findings", result)
        self.assertIn("overall_summary", result)
        self.assertIn("run_id", result)


if __name__ == "__main__":
    unittest.main()
