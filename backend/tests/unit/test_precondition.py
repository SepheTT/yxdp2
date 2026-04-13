"""Phase C: Unit tests for conservative precondition logic.

Covers _resolve_fact_path, _check_precondition, and _check_preconditions
across unknown/no/missing-path/bad-operator/bad-root scenarios.
"""
from __future__ import annotations

import unittest

from app.graph.nodes.run_reasoning_units import (
    _check_precondition,
    _check_preconditions,
    _resolve_fact_path,
)


class TestResolveFactPath(unittest.TestCase):
    """Tests for _resolve_fact_path."""

    def test_clinical_facts_path(self):
        val, err = _resolve_fact_path(
            "clinical_facts.clinical_typing.stroke_type",
            {}, {"clinical_typing": {"stroke_type": "ischemic"}},
        )
        self.assertIsNone(err)
        self.assertEqual(val, "ischemic")

    def test_patient_facts_path(self):
        val, err = _resolve_fact_path(
            "patient_facts.diagnoses",
            {"diagnoses": ["TIA"]}, {},
        )
        self.assertIsNone(err)
        self.assertEqual(val, ["TIA"])

    def test_missing_intermediate(self):
        val, err = _resolve_fact_path(
            "clinical_facts.clinical_typing.gi_bleeding_event",
            {}, {},
        )
        self.assertIsNone(err)
        self.assertIsNone(val)

    def test_invalid_root_returns_error(self):
        val, err = _resolve_fact_path(
            "clinical_fact.clinical_typing.stroke_type",  # typo: clinical_fact
            {}, {"clinical_typing": {"stroke_type": "ischemic"}},
        )
        self.assertIsNotNone(err)
        self.assertIn("unsupported fact root", err)
        self.assertIsNone(val)

    def test_empty_path(self):
        val, err = _resolve_fact_path("", {}, {})
        self.assertIsNotNone(err)
        self.assertIn("unsupported fact root", err)


class TestCheckPrecondition(unittest.TestCase):
    """Tests for _check_precondition with various operators and values."""

    def _pc(self, **overrides):
        base = {
            "type": "fact_flag",
            "path": "clinical_facts.clinical_typing.gi_bleeding_event",
            "operator": "truthy",
        }
        base.update(overrides)
        return base

    def _cf(self, value):
        return {"clinical_typing": {"gi_bleeding_event": value}}

    # --- truthy operator ---

    def test_truthy_yes(self):
        met, conf = _check_precondition(self._pc(), {}, self._cf("yes"))
        self.assertTrue(met)

    def test_truthy_unknown_is_low_confidence(self):
        met, conf = _check_precondition(self._pc(), {}, self._cf("unknown"))
        self.assertFalse(met)
        self.assertEqual(conf, "low")

    def test_truthy_no_is_high_confidence(self):
        met, conf = _check_precondition(self._pc(), {}, self._cf("no"))
        self.assertFalse(met)
        self.assertEqual(conf, "high")

    def test_truthy_false_is_high_confidence(self):
        met, conf = _check_precondition(self._pc(), {}, self._cf("false"))
        self.assertFalse(met)
        self.assertEqual(conf, "high")

    def test_truthy_missing_path_is_low_confidence(self):
        met, conf = _check_precondition(self._pc(), {}, {})
        self.assertFalse(met)
        self.assertEqual(conf, "low")

    # --- contains operator ---

    def test_contains_in_list(self):
        pc = self._pc(
            path="clinical_facts.clinical_typing.acute_flags",
            operator="contains", value="possible_gi_bleeding",
        )
        cf = {"clinical_typing": {"acute_flags": ["possible_gi_bleeding", "stroke"]}}
        met, conf = _check_precondition(pc, {}, cf)
        self.assertTrue(met)

    def test_contains_not_in_list(self):
        pc = self._pc(
            path="clinical_facts.clinical_typing.acute_flags",
            operator="contains", value="possible_gi_bleeding",
        )
        cf = {"clinical_typing": {"acute_flags": ["stroke"]}}
        met, conf = _check_precondition(pc, {}, cf)
        self.assertFalse(met)
        self.assertEqual(conf, "high")

    # --- equals operator ---

    def test_equals_match(self):
        pc = self._pc(operator="equals", value="yes")
        met, _ = _check_precondition(pc, {}, self._cf("yes"))
        self.assertTrue(met)

    def test_equals_no_match(self):
        pc = self._pc(operator="equals", value="yes")
        met, _ = _check_precondition(pc, {}, self._cf("no"))
        self.assertFalse(met)

    # --- not_equals operator ---

    def test_not_equals(self):
        pc = self._pc(operator="not_equals", value="unknown")
        met, _ = _check_precondition(pc, {}, self._cf("yes"))
        self.assertTrue(met)

    # --- unknown operator → conservative (met) ---

    def test_unknown_operator_treated_as_met(self):
        pc = self._pc(operator="bogus_op")
        met, conf = _check_precondition(pc, {}, self._cf("yes"))
        self.assertTrue(met)

    # --- bad root → conservative (met, logged warning) ---

    def test_bad_root_treated_as_met(self):
        pc = self._pc(path="typo_root.clinical_typing.gi_bleeding_event")
        met, conf = _check_precondition(pc, {}, self._cf("yes"))
        self.assertTrue(met)
        self.assertEqual(conf, "high")


class TestCheckPreconditions(unittest.TestCase):
    """Tests for _check_preconditions (unit-level orchestration)."""

    def _unit(self, preconditions=None):
        return {
            "unit_id": "test_unit",
            "unit_name": "Test Unit",
            "checkpoints": [
                {"id": "CP-01", "check": "test checkpoint", "severity": "high"},
            ],
            "preconditions": preconditions,
        }

    def test_no_preconditions_no_shortcircuit(self):
        outcomes, short = _check_preconditions(self._unit(), {}, {})
        self.assertFalse(short)
        self.assertEqual(outcomes, [])

    def test_high_confidence_fail_produces_na(self):
        unit = self._unit([{
            "type": "fact_flag",
            "path": "clinical_facts.clinical_typing.gi_bleeding_event",
            "operator": "truthy",
            "on_high_confidence_fail": "na",
            "on_low_confidence_fail": "skipped",
            "reason_code": "no_bleed",
        }])
        outcomes, short = _check_preconditions(
            unit, {}, {"clinical_typing": {"gi_bleeding_event": "no"}},
        )
        self.assertTrue(short)
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0]["status"], "na")
        self.assertEqual(outcomes[0]["source"], "precondition")
        self.assertEqual(outcomes[0]["raw_result"], "not_applicable")

    def test_low_confidence_fail_produces_skipped(self):
        unit = self._unit([{
            "type": "fact_flag",
            "path": "clinical_facts.clinical_typing.gi_bleeding_event",
            "operator": "truthy",
            "on_high_confidence_fail": "na",
            "on_low_confidence_fail": "skipped",
            "reason_code": "no_bleed",
        }])
        outcomes, short = _check_preconditions(
            unit, {}, {"clinical_typing": {"gi_bleeding_event": "unknown"}},
        )
        self.assertTrue(short)
        self.assertEqual(outcomes[0]["status"], "skipped")
        self.assertEqual(outcomes[0]["raw_result"], "signal_absent")

    def test_precondition_met_no_shortcircuit(self):
        unit = self._unit([{
            "type": "fact_flag",
            "path": "clinical_facts.clinical_typing.gi_bleeding_event",
            "operator": "truthy",
            "on_high_confidence_fail": "na",
            "on_low_confidence_fail": "skipped",
        }])
        outcomes, short = _check_preconditions(
            unit, {}, {"clinical_typing": {"gi_bleeding_event": "yes"}},
        )
        self.assertFalse(short)
        self.assertEqual(outcomes, [])

    def test_multiple_checkpoints_all_get_outcomes(self):
        unit = self._unit([{
            "type": "fact_flag",
            "path": "clinical_facts.clinical_typing.gi_bleeding_event",
            "operator": "truthy",
            "on_high_confidence_fail": "na",
            "on_low_confidence_fail": "skipped",
        }])
        unit["checkpoints"] = [
            {"id": "CP-01", "check": "a", "severity": "x"},
            {"id": "CP-02", "check": "b", "severity": "y"},
        ]
        outcomes, short = _check_preconditions(
            unit, {}, {"clinical_typing": {"gi_bleeding_event": "no"}},
        )
        self.assertTrue(short)
        self.assertEqual(len(outcomes), 2)
        self.assertEqual(outcomes[0]["checkpoint_id"], "CP-01")
        self.assertEqual(outcomes[1]["checkpoint_id"], "CP-02")


if __name__ == "__main__":
    unittest.main()
