"""A5 runner input-guards (pure logic, NO DB / NO LLM / NO PHI).

Covers the two entry-protection holes found in review: the --limit slice (negative
/ zero must be rejected; --limit and --execute-all must be mutually exclusive) and the
hard assertion that a real run actually produced a contract result.json.
"""
from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "a5"))
import run_acceptance as ra  # noqa: E402

SCHEMA = "ppi_single_agentic_findings_v1"


class TestLimitGuard(unittest.TestCase):
    def test_positive_int_accepts_one(self):
        self.assertEqual(ra._positive_int("1"), 1)

    def test_positive_int_rejects_zero_and_negative(self):
        for bad in ("0", "-1", "-59"):
            with self.assertRaises(argparse.ArgumentTypeError):
                ra._positive_int(bad)

    def test_negative_limit_is_rejected_at_parse(self):
        # would previously slice records[:-1] and silently run all-but-one
        with self.assertRaises(SystemExit):
            ra.main(["--version-id", "x", "--flag", "off", "--confirm-real", "--limit", "-1"])

    def test_limit_and_execute_all_mutually_exclusive(self):
        # --execute-all would previously override a small --limit and run the whole corpus
        with self.assertRaises(SystemExit):
            ra.main(["--version-id", "x", "--flag", "off", "--confirm-real", "--limit", "1", "--execute-all"])


class TestRunOutputAssertion(unittest.TestCase):
    def test_none_result_fails(self):
        with self.assertRaises(AssertionError):
            ra._assert_run_output(None, flag_on=False, raw_saved=False)

    def test_schema_mismatch_fails(self):
        with self.assertRaises(AssertionError):
            ra._assert_run_output({"schema_version": "wrong"}, flag_on=False, raw_saved=True)

    def test_flag_off_requires_raw_saved_and_no_ecl_summary(self):
        good = {"schema_version": SCHEMA, "records": []}
        ra._assert_run_output(good, flag_on=False, raw_saved=True)  # ok
        with self.assertRaises(AssertionError):  # not archived
            ra._assert_run_output(good, flag_on=False, raw_saved=False)
        polluted = {"schema_version": SCHEMA, "evidence_convergence_summary": {"status": "passed"}}
        with self.assertRaises(AssertionError):  # flag OFF must carry no ECL summary
            ra._assert_run_output(polluted, flag_on=False, raw_saved=True)

    def test_flag_on_requires_ecl_summary(self):
        with_summary = {"schema_version": SCHEMA, "evidence_convergence_summary": {"status": "passed"}}
        ra._assert_run_output(with_summary, flag_on=True, raw_saved=False)  # ok
        without = {"schema_version": SCHEMA, "records": []}
        with self.assertRaises(AssertionError):  # ECL hook did not fire
            ra._assert_run_output(without, flag_on=True, raw_saved=False)


if __name__ == "__main__":
    unittest.main()
