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


if __name__ == "__main__":
    unittest.main()
