from __future__ import annotations

import ast
import unittest
from pathlib import Path

from app.services.skill_normalizer.publish_gate_errors import (
    PublishGateError,
    normalize_publish_gate_exception,
    readiness_http_detail_for_publish_gate_error,
    readiness_for_publish_gate_error,
)


class PublishGateErrorTests(unittest.TestCase):
    def test_typed_error_keeps_structured_completion_details(self) -> None:
        error = PublishGateError("rejected_completion_contract_invalid", {"detail": "missing format"})
        self.assertIsInstance(error, ValueError)
        self.assertEqual(error.code, "rejected_completion_contract_invalid")
        self.assertEqual(error.params["detail"], "missing format")

    def test_unknown_string_normalizes_without_clinical_parser(self) -> None:
        error = normalize_publish_gate_exception(ValueError("validation_failed"))
        self.assertEqual(error.code, "validation_failed")
        self.assertEqual(error.params, {})

    def test_readiness_map_consumes_typed_error_code_and_params(self) -> None:
        readiness = readiness_for_publish_gate_error(
            PublishGateError("rejected_completion_contract_invalid", {"detail": "missing format"}))
        self.assertIn("missing format", readiness["message_zh"])
        self.assertIn("completion", readiness["fix_hint_zh"])

    def test_http_detail_only_wraps_publish_gate_errors(self) -> None:
        detail = readiness_http_detail_for_publish_gate_error(
            PublishGateError("rejected_completion_contract_invalid", {"detail": "missing format"})
        )

        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(detail["code"], "rejected_completion_contract_invalid")
        self.assertIn("publish_gate_readiness", detail)
        self.assertEqual(detail["message"], detail["publish_gate_readiness"]["message_zh"])
        self.assertIsNone(readiness_http_detail_for_publish_gate_error(ValueError("unrelated_validation_error")))

    def test_publish_gate_has_no_raw_value_error_raises(self) -> None:
        backend_dir = Path(__file__).resolve().parents[2]
        publish_gate_path = backend_dir / "app/services/skill_normalizer/publish_gate.py"
        tree = ast.parse(publish_gate_path.read_text(encoding="utf-8"), filename=str(publish_gate_path))

        raw_value_error_lines: list[int] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Raise):
                continue
            call = node.exc
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "ValueError":
                raw_value_error_lines.append(node.lineno)

        self.assertEqual(raw_value_error_lines, [])


if __name__ == "__main__":
    unittest.main()
