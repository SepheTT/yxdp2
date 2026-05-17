from __future__ import annotations

import unittest

from app.graph.nodes.chart_qc_json_parser import parse_chart_qc_json_output


class ChartQcJsonParserTests(unittest.TestCase):
    def test_extracts_fenced_json_with_prefix_and_suffix(self) -> None:
        result = parse_chart_qc_json_output(
            '模型输出如下：\n```json\n{"results":[{"id":"A"}]}\n```\n请查收。'
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.objects[0]["results"][0]["id"], "A")
        self.assertIn("strip_fences", result.repair_actions)
        self.assertIn("trim_prefix", result.repair_actions)
        self.assertIn("trim_suffix", result.repair_actions)

    def test_extra_data_multiple_objects_is_unsupported_batched_response(self) -> None:
        result = parse_chart_qc_json_output('{"results":[]} {"results":[]}')

        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unsupported_batched_response")
        self.assertEqual(result.object_count, 2)

    def test_empty_response_reports_expecting_value(self) -> None:
        result = parse_chart_qc_json_output("")

        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "json_parse_failed")
        self.assertIn("Expecting value", result.error_message or "")

    def test_unterminated_string_reports_truncated_json(self) -> None:
        result = parse_chart_qc_json_output('{"results":[{"id":"A","reasoning":"unterminated}]}')

        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "json_parse_truncated")
        self.assertIn("Unterminated string", result.error_message or "")


if __name__ == "__main__":
    unittest.main()
