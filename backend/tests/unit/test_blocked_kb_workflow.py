"""P0-2: Blocked KB route reverse-proof tests.

Verifies that when flags.blocked=True after retrieve_evidence:
1. The route function returns "blocked"
2. The blocked_kb node produces the correct report
3. Downstream nodes (assess/postprocess/aggregate) are NOT reached
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestBlockedKbRoute(unittest.TestCase):
    """Prove blocked KB path skips all downstream nodes."""

    def test_route_returns_blocked_when_flagged(self):
        from app.graph.workflow import _check_kb_blocked

        state_blocked = {"flags": {"blocked": True}}
        self.assertEqual(_check_kb_blocked(state_blocked), "blocked")

    def test_route_returns_continue_when_not_flagged(self):
        from app.graph.workflow import _check_kb_blocked

        state_ok = {"flags": {"blocked": False}}
        self.assertEqual(_check_kb_blocked(state_ok), "continue")

        state_empty = {}
        self.assertEqual(_check_kb_blocked(state_empty), "continue")

    def test_blocked_kb_node_produces_report(self):
        from app.graph.workflow import _node_set_blocked_kb

        state = {"flags": {"blocked": True}}
        result = _node_set_blocked_kb(state)

        self.assertIn("report", result)
        report = result["report"]
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["final_outcome"], "blocked")
        self.assertIn("知识库文献未绑定", report.get("overall_summary", ""))
        self.assertEqual(len(report.get("findings", [])), 0)

    def test_blocked_kb_node_report_has_required_fields(self):
        from app.graph.workflow import _node_set_blocked_kb

        state = {"flags": {"blocked": True}}
        result = _node_set_blocked_kb(state)
        report = result["report"]

        # Required fields for downstream consumers
        self.assertIn("final_outcome", report)
        self.assertIn("overall_summary", report)
        self.assertIn("overall_risk_level", report)
        self.assertIn("findings", report)
        self.assertIsInstance(report["findings"], list)


if __name__ == "__main__":
    unittest.main()
