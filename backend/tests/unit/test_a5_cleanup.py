"""A5 cleanup eval-source-id collection (pure logic, NO DB / NO PHI).

cleanup must reclaim Phase-3 eval verifier audit rows too — both the ledgered per-eval
source_ids and the legacy fixed 'a5-eval' (rows created before eval got a unique id).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "a5"))
import cleanup  # noqa: E402


class TestCollectEvalSourceIds(unittest.TestCase):
    def test_always_includes_legacy(self):
        self.assertEqual(cleanup._collect_eval_source_ids([]), ["a5-eval"])

    def test_includes_ledgered_eval_ids(self):
        entries = [
            {"type": "publish", "skill_id": "x"},
            {"type": "eval", "eval_source_id": "a5-eval-aaaa1111"},
            {"type": "run", "run_id": "r1"},
            {"type": "eval", "eval_source_id": "a5-eval-bbbb2222"},
        ]
        self.assertEqual(
            cleanup._collect_eval_source_ids(entries),
            ["a5-eval", "a5-eval-aaaa1111", "a5-eval-bbbb2222"],
        )

    def test_dedups_and_ignores_eval_without_id(self):
        entries = [
            {"type": "eval", "eval_source_id": "a5-eval-aaaa1111"},
            {"type": "eval", "eval_source_id": "a5-eval-aaaa1111"},  # dup
            {"type": "eval"},  # malformed, no id → ignored
        ]
        self.assertEqual(
            cleanup._collect_eval_source_ids(entries),
            ["a5-eval", "a5-eval-aaaa1111"],
        )


if __name__ == "__main__":
    unittest.main()
