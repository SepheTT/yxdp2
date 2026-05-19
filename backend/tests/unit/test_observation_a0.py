"""Phase A0 tests: emit_outcome schema + build_outcome_summary."""
import unittest

from app.graph.nodes.run_reasoning_units import (
    emit_outcome,
    map_raw_result_to_status,
    build_outcome_summary,
)


class TestEmitOutcome(unittest.TestCase):
    def _unit(self, **kw):
        return {"unit_id": "u1", "unit_name": "Test Unit", **kw}

    def _cp(self, **kw):
        return {"id": "CP-01", "check": "Test checkpoint", "severity": "medium", **kw}

    def test_llm_pass_outcome(self):
        o = emit_outcome(
            unit=self._unit(), checkpoint=self._cp(),
            raw_result="pass", status="pass", source="llm",
            confidence=0.82, rationale="Looks good",
        )
        self.assertEqual(o["raw_result"], "pass")
        self.assertEqual(o["status"], "pass")
        self.assertEqual(o["source"], "llm")
        self.assertTrue(o["clinician_visible"])
        self.assertEqual(o["confidence"], 0.82)
        self.assertEqual(o["unit_id"], "u1")
        self.assertEqual(o["checkpoint_id"], "CP-01")

    def test_llm_fail_maps_to_issue(self):
        o = emit_outcome(
            unit=self._unit(), checkpoint=self._cp(),
            raw_result="fail", status="issue", source="llm",
        )
        self.assertEqual(o["raw_result"], "fail")
        self.assertEqual(o["status"], "issue")
        self.assertTrue(o["clinician_visible"])

    def test_parser_error_not_clinician_visible(self):
        o = emit_outcome(
            unit=self._unit(), checkpoint=self._cp(),
            raw_result="parse_error", status="error", source="parser",
        )
        self.assertEqual(o["status"], "error")
        self.assertFalse(o["clinician_visible"])

    def test_timeout_not_clinician_visible(self):
        o = emit_outcome(
            unit=self._unit(), checkpoint=self._cp(),
            raw_result="timeout", status="error", source="timeout",
        )
        self.assertFalse(o["clinician_visible"])

    def test_precondition_na_is_clinician_visible(self):
        o = emit_outcome(
            unit=self._unit(), checkpoint=self._cp(),
            raw_result="not_applicable", status="na", source="precondition",
        )
        self.assertTrue(o["clinician_visible"])
        self.assertEqual(o["status"], "na")

    def test_precondition_skipped_is_clinician_visible(self):
        o = emit_outcome(
            unit=self._unit(), checkpoint=self._cp(),
            raw_result="signal_absent", status="skipped", source="precondition",
        )
        self.assertTrue(o["clinician_visible"])
        self.assertEqual(o["status"], "skipped")

    def test_completion_policy_insufficient(self):
        o = emit_outcome(
            unit=self._unit(), checkpoint=self._cp(),
            raw_result="missing", status="insufficient", source="completion_policy",
        )
        self.assertTrue(o["clinician_visible"])
        self.assertEqual(o["status"], "insufficient")

    def test_invalid_status_falls_to_error(self):
        o = emit_outcome(
            unit=self._unit(), checkpoint=self._cp(),
            raw_result="garbage", status="garbage_status", source="llm",
        )
        self.assertEqual(o["status"], "error")

    def test_truncation_limits(self):
        o = emit_outcome(
            unit=self._unit(), checkpoint=self._cp(),
            raw_result="pass", status="pass", source="llm",
            rationale="x" * 1000,
            recommendation="y" * 500,
            kb_query_hints=["h"] * 10,
            selected_section_ids=["s"] * 30,
            selected_fact_paths=["f"] * 40,
        )
        self.assertLessEqual(len(o["rationale"]), 500)
        self.assertLessEqual(len(o["recommendation"]), 300)
        self.assertLessEqual(len(o["kb_query_hints"]), 5)
        self.assertLessEqual(len(o["selected_section_ids"]), 20)
        self.assertLessEqual(len(o["selected_fact_paths"]), 30)

    def test_selected_inputs_preserved(self):
        o = emit_outcome(
            unit=self._unit(), checkpoint=self._cp(),
            raw_result="pass", status="pass", source="llm",
            selected_section_ids=["orders#1", "daily_progress_note#3"],
            selected_fact_paths=["medications", "stroke_type"],
            missing_required_inputs=["nursing_note"],
            batch_id="1/2",
        )
        self.assertEqual(o["selected_section_ids"], ["orders#1", "daily_progress_note#3"])
        self.assertEqual(o["selected_fact_paths"], ["medications", "stroke_type"])
        self.assertEqual(o["missing_required_inputs"], ["nursing_note"])
        self.assertEqual(o["batch_id"], "1/2")

    def test_rule_metadata_is_preserved_for_public_projection(self):
        o = emit_outcome(
            unit=self._unit(),
            checkpoint=self._cp(
                rule_id="chart_qc_0519_rule_1_1_1",
                rule_code="1.1.1",
                rule_name="入院记录完整",
                rule_group_code="1.1",
                rule_group_name="入院",
                qc_category="内涵质控",
                qc_lane="content_qc",
                deduct_points=0,
                single_reject=False,
                trigger_condition="发现入院记录不完整",
                evidence_required=True,
                evidence_fields=["case_quote", "section_type"],
                applicable_when="存在入院记录",
                not_applicable_when="非住院病历",
                requires_system_data=False,
                source_row_id="1",
            ),
            raw_result="pass",
            status="pass",
            source="llm",
        )

        self.assertEqual(o["rule_code"], "1.1.1")
        self.assertEqual(o["rule_name"], "入院记录完整")
        self.assertEqual(o["qc_category"], "内涵质控")
        self.assertEqual(o["qc_lane"], "content_qc")
        self.assertEqual(o["deduct_points"], 0)
        self.assertEqual(o["single_reject"], False)
        self.assertEqual(o["checkpoint_metadata"]["rule_group_name"], "入院")
        self.assertEqual(o["checkpoint_metadata"]["evidence_fields"], ["case_quote", "section_type"])


class TestMapRawResultToStatus(unittest.TestCase):
    def test_known_mappings(self):
        self.assertEqual(map_raw_result_to_status("pass"), "pass")
        self.assertEqual(map_raw_result_to_status("na"), "na")
        self.assertEqual(map_raw_result_to_status("fail"), "issue")
        self.assertEqual(map_raw_result_to_status("needs_plan"), "needs_plan")
        self.assertEqual(map_raw_result_to_status("insufficient_info"), "insufficient")

    def test_unknown_defaults_to_insufficient(self):
        self.assertEqual(map_raw_result_to_status("unknown"), "insufficient")
        self.assertEqual(map_raw_result_to_status(""), "insufficient")


class TestBuildOutcomeSummary(unittest.TestCase):
    def test_basic_summary(self):
        outcomes = [
            {"unit_id": "u1", "status": "pass"},
            {"unit_id": "u1", "status": "needs_plan"},
            {"unit_id": "u2", "status": "na"},
            {"unit_id": "u2", "status": "error"},
        ]
        summary = build_outcome_summary(outcomes)
        self.assertEqual(summary["total_units"], 2)
        self.assertEqual(summary["total_checkpoints"], 4)
        self.assertEqual(summary["pass"], 1)
        self.assertEqual(summary["needs_plan"], 1)
        self.assertEqual(summary["na"], 1)
        self.assertEqual(summary["error"], 1)
        self.assertEqual(summary["issue"], 0)
        self.assertEqual(summary["insufficient"], 0)
        self.assertEqual(summary["skipped"], 0)

    def test_empty_outcomes(self):
        summary = build_outcome_summary([])
        self.assertEqual(summary["total_units"], 0)
        self.assertEqual(summary["total_checkpoints"], 0)


if __name__ == "__main__":
    unittest.main()
