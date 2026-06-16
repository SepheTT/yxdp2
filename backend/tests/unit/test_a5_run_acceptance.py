"""A5 runner input-guards (pure logic, NO DB / NO LLM / NO PHI).

Covers the two entry-protection holes found in review: the --limit slice (negative
/ zero must be rejected; --limit and --execute-all must be mutually exclusive) and the
hard assertion that a real run actually produced a contract result.json.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "a5"))
import run_acceptance as ra  # noqa: E402

SCHEMA = "ppi_single_agentic_findings_v1"


class TestEligibleRecords(unittest.TestCase):
    RECS = [{"record_id": "a5_0001"}, {"record_id": "a5_0002"}, {"record_id": "a5_0003"}]

    def test_no_skip_returns_all(self):
        elig, skipped = ra._eligible_records(self.RECS, skip_existing_raw=False, raw_dir=Path("/nope"))
        self.assertEqual(len(elig), 3)
        self.assertEqual(skipped, 0)

    def test_skip_drops_already_collected(self):
        with tempfile.TemporaryDirectory() as d:
            raw = Path(d)
            (raw / "a5_0001.json").write_text("{}", encoding="utf-8")  # already collected
            elig, skipped = ra._eligible_records(self.RECS, skip_existing_raw=True, raw_dir=raw)
            self.assertEqual([r["record_id"] for r in elig], ["a5_0002", "a5_0003"])
            self.assertEqual(skipped, 1)

    def test_skip_with_none_collected_returns_all(self):
        with tempfile.TemporaryDirectory() as d:
            elig, skipped = ra._eligible_records(self.RECS, skip_existing_raw=True, raw_dir=Path(d))
            self.assertEqual(len(elig), 3)
            self.assertEqual(skipped, 0)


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

    def test_skip_existing_raw_rejected_for_flag_on(self):
        # flag-ON writes no raw → skip-existing-raw would skip every baselined record
        with self.assertRaises(SystemExit):
            ra.main(["--version-id", "x", "--flag", "on", "--skip-existing-raw", "--limit", "1"])

    def test_target_raw_count_rejected_for_flag_on(self):
        with self.assertRaises(SystemExit):
            ra.main(["--version-id", "x", "--flag", "on", "--confirm-real", "--target-raw-count", "20"])

    def test_limit_and_target_raw_count_mutually_exclusive(self):
        with self.assertRaises(SystemExit):
            ra.main(["--version-id", "x", "--flag", "off", "--confirm-real", "--limit", "1", "--target-raw-count", "20"])

    def test_target_raw_count_must_be_positive(self):
        with self.assertRaises(SystemExit):
            ra.main(["--version-id", "x", "--flag", "off", "--confirm-real", "--target-raw-count", "0"])


class TestStopReason(unittest.TestCase):
    def _kw(self, **over):
        base = dict(attempts=0, raw_now=0, n_failures=0, limit=None, execute_all=False,
                    target_raw_count=None, max_failures=3, continue_on_error=False)
        base.update(over)
        return base

    def test_execute_all_never_stops_on_count(self):
        self.assertIsNone(ra._stop_reason(**self._kw(execute_all=True, attempts=999, raw_now=999)))

    def test_limit_stops_at_attempts(self):
        self.assertIsNone(ra._stop_reason(**self._kw(limit=5, attempts=4)))
        self.assertIsNotNone(ra._stop_reason(**self._kw(limit=5, attempts=5)))

    def test_target_raw_count_stops_when_reached(self):
        self.assertIsNone(ra._stop_reason(**self._kw(target_raw_count=20, raw_now=19)))
        self.assertIsNotNone(ra._stop_reason(**self._kw(target_raw_count=20, raw_now=20)))

    def test_max_failures_only_with_continue_on_error(self):
        # exceeds max_failures but continue_on_error off → not this stop condition
        self.assertIsNone(ra._stop_reason(**self._kw(target_raw_count=99, raw_now=0, n_failures=9, continue_on_error=False)))
        self.assertIsNotNone(ra._stop_reason(**self._kw(target_raw_count=99, raw_now=0, n_failures=4, max_failures=3, continue_on_error=True)))


class TestFailureRecord(unittest.TestCase):
    def test_counts_only_no_case_content(self):
        fr = ra._build_failure_record(record_id="a5_0012", run_id="r-123",
                                      status="failed", error_stage="execution",
                                      exc=RuntimeError("400 Bad Request for prescription with 反流性食管炎"))
        self.assertEqual(fr["type"], "run_error")
        self.assertEqual(set(fr), {"type", "record_id", "run_id", "status", "error_stage", "error_text_hash"})
        self.assertEqual(len(fr["error_text_hash"]), 16)
        # the verbatim exception text (which could echo case content) must NOT be stored
        self.assertNotIn("error_text", fr)
        self.assertNotIn("反流性食管炎", json.dumps(fr, ensure_ascii=False))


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
