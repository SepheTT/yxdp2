import unittest

from scripts import chart_qc_flow_validation as flow_validation


class ChartQcFlowValidationVerdictTest(unittest.TestCase):
    def _base_chart_qc(self, *, max_event_gap_seconds: float) -> dict:
        return {
            "full_flow_run": {
                "status": "success",
                "max_event_gap_seconds": max_event_gap_seconds,
                "segment_diagnostic_count": 0,
                "runtime_diagnostic_count": 0,
            },
            "cancel_flow_run": {"status": "cancelled"},
        }

    def _base_cross_skill(self) -> dict:
        return {
            "general_skill": {"status": "success"},
            "medication_case_skill": {"status": "success"},
        }

    def test_long_event_gap_adds_warning(self) -> None:
        verdict = flow_validation._verdict(
            chart_qc=self._base_chart_qc(max_event_gap_seconds=241.0),
            cross_skill=self._base_cross_skill(),
        )

        self.assertEqual(verdict["flow_pack_status"], "pass_with_known_warning")
        self.assertIn(flow_validation.LONG_EVENT_GAP_WARNING_CODE, verdict["warnings"])

    def test_normal_event_gap_does_not_add_warning(self) -> None:
        verdict = flow_validation._verdict(
            chart_qc=self._base_chart_qc(max_event_gap_seconds=240.0),
            cross_skill=self._base_cross_skill(),
        )

        self.assertEqual(verdict["flow_pack_status"], "pass")
        self.assertNotIn(flow_validation.LONG_EVENT_GAP_WARNING_CODE, verdict["warnings"])

    def test_missing_event_gap_does_not_add_warning(self) -> None:
        chart_qc = self._base_chart_qc(max_event_gap_seconds=0)
        chart_qc["full_flow_run"].pop("max_event_gap_seconds")

        verdict = flow_validation._verdict(chart_qc=chart_qc, cross_skill=self._base_cross_skill())

        self.assertEqual(verdict["flow_pack_status"], "pass")
        self.assertNotIn(flow_validation.LONG_EVENT_GAP_WARNING_CODE, verdict["warnings"])

    def test_long_event_gap_coexists_with_diagnostic_warnings(self) -> None:
        chart_qc = self._base_chart_qc(max_event_gap_seconds=300.0)
        chart_qc["full_flow_run"]["segment_diagnostic_count"] = 1
        chart_qc["full_flow_run"]["runtime_diagnostic_count"] = 1

        verdict = flow_validation._verdict(chart_qc=chart_qc, cross_skill=self._base_cross_skill())

        self.assertEqual(verdict["flow_pack_status"], "pass_with_known_warning")
        self.assertEqual(
            verdict["warnings"],
            [
                "chart_qc_segment_diagnostics_present",
                "chart_qc_runtime_diagnostics_present",
                flow_validation.LONG_EVENT_GAP_WARNING_CODE,
            ],
        )

    def test_event_gap_summary_includes_top_gap_context(self) -> None:
        summary = flow_validation._event_gap_summary(
            [
                {"seq": 1, "status": "start", "label": "parse", "created_at": "2026-05-16T00:00:00+00:00"},
                {"seq": 2, "status": "done", "label": "parse", "created_at": "2026-05-16T00:00:05+00:00"},
                {"seq": 3, "status": "done", "label": "reason", "created_at": "2026-05-16T00:05:05+00:00"},
            ]
        )

        self.assertEqual(summary["max_event_gap_seconds"], 300.0)
        self.assertEqual(summary["top_event_gaps"][0]["gap_seconds"], 300.0)
        self.assertEqual(summary["top_event_gaps"][0]["from_event"]["seq"], 2)
        self.assertEqual(summary["top_event_gaps"][0]["to_event"]["seq"], 3)

    def test_trace_retry_recovery_map_converts_segment_index_to_one_based(self) -> None:
        recovery = flow_validation._trace_retry_recovery_map(
            {
                "llm_events": [
                    {
                        "task": "extract_segment_facts",
                        "segment_index": 5,
                        "parse_retry_attempted": True,
                        "parse_retry_recovered": False,
                        "parse_detail": {
                            "initial_error_code": "json_parse_truncated",
                            "retry_error_code": "json_parse_failed",
                        },
                    }
                ]
            }
        )

        self.assertEqual(
            recovery[("extract_segment_facts", "6")],
            {
                "parse_retry_attempted": True,
                "parse_retry_recovered": False,
                "initial_error_code": "json_parse_truncated",
                "retry_error_code": "json_parse_failed",
            },
        )

    def test_operator_notes_include_default_phi_boundary_note(self) -> None:
        notes = flow_validation._operator_notes(["Fresh validation after publish."])

        self.assertEqual(notes[0], flow_validation.PHI_BOUNDARY_OPERATOR_NOTE)
        self.assertIn("Fresh validation after publish.", notes)

    def test_operator_notes_do_not_duplicate_default_phi_note(self) -> None:
        notes = flow_validation._operator_notes([flow_validation.PHI_BOUNDARY_OPERATOR_NOTE])

        self.assertEqual(notes, [flow_validation.PHI_BOUNDARY_OPERATOR_NOTE])


if __name__ == "__main__":
    unittest.main()
