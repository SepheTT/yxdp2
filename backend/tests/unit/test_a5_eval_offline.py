"""A5 Phase 3 offline-eval safety gates (pure arg logic, NO DB / NO LLM / NO PHI).

eval_offline.py sends each raw's clinical conclusions + evidence snippets to the real
verifier LLM, so it must carry the SAME posture as run_acceptance.py: explicit
--confirm-real (unless --allow-mock), positive --limit, and real mode must bound the
file count (--limit N or --execute-all), never default to all.
"""
from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "a5"))
import eval_offline as eo  # noqa: E402


class TestPositiveInt(unittest.TestCase):
    def test_accepts_one(self):
        self.assertEqual(eo._positive_int("1"), 1)

    def test_rejects_zero_and_negative(self):
        for bad in ("0", "-1"):
            with self.assertRaises(argparse.ArgumentTypeError):
                eo._positive_int(bad)


class TestEvalSourceId(unittest.TestCase):
    def test_prefix_and_uniqueness(self):
        a, b = eo._new_eval_source_id(), eo._new_eval_source_id()
        self.assertTrue(a.startswith("a5-eval-"))
        self.assertNotEqual(a, b)  # unique per eval → cleanup can reclaim by id


class TestEvalGates(unittest.TestCase):
    def test_no_mode_flag_refused(self):
        # neither --confirm-real nor --allow-mock → required mutually-exclusive group fails
        with self.assertRaises(SystemExit):
            eo.main(["--version-id", "x"])

    def test_confirm_real_and_allow_mock_mutually_exclusive(self):
        with self.assertRaises(SystemExit):
            eo.main(["--version-id", "x", "--confirm-real", "--allow-mock", "--limit", "1"])

    def test_confirm_real_requires_limit_or_execute_all(self):
        # real mode must bound the file count — no default full run
        with self.assertRaises(SystemExit):
            eo.main(["--version-id", "x", "--confirm-real"])

    def test_negative_limit_rejected(self):
        with self.assertRaises(SystemExit):
            eo.main(["--version-id", "x", "--confirm-real", "--limit", "-1"])

    def test_limit_and_execute_all_mutually_exclusive(self):
        with self.assertRaises(SystemExit):
            eo.main(["--version-id", "x", "--confirm-real", "--limit", "1", "--execute-all"])


if __name__ == "__main__":
    unittest.main()
