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






if __name__ == "__main__":
    unittest.main()
