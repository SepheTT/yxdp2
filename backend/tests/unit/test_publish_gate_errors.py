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
    def test_typed_error_preserves_legacy_audit_message(self) -> None:
        error = PublishGateError("audit_field_missing", {"field": "method_compile_hash"})

        self.assertIsInstance(error, ValueError)
        self.assertEqual(str(error), "audit_field_missing: method_compile_hash")
        self.assertEqual(error.code, "audit_field_missing")
        self.assertEqual(error.params["field"], "method_compile_hash")

    def test_legacy_parameterized_string_normalizes_to_typed_error(self) -> None:
        error = normalize_publish_gate_exception(
            ValueError("clinical_table_batch_supported_package_invalid:manifest_schema,hash")
        )

        self.assertEqual(error.code, "clinical_table_batch_supported_package_invalid")
        self.assertEqual(error.params["codes"], "manifest_schema,hash")
        self.assertEqual(str(error), "clinical_table_batch_supported_package_invalid:manifest_schema,hash")

    def test_readiness_map_consumes_typed_error_code_and_params(self) -> None:
        readiness = readiness_for_publish_gate_error(
            PublishGateError("method_run_assertion_failed", {"reasons": "missing_knowledge_evidence"})
        )

        self.assertEqual(readiness["code"], "method_run_assertion_failed")
        self.assertEqual(readiness["params"], {"reasons": "missing_knowledge_evidence"})
        self.assertIn("missing_knowledge_evidence", readiness["message_zh"])
        self.assertIn("dryrun", readiness["fix_hint_zh"])

    def test_http_detail_only_wraps_publish_gate_errors(self) -> None:
        detail = readiness_http_detail_for_publish_gate_error(
            PublishGateError("audit_field_missing", {"field": "method_compile_hash"})
        )

        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(detail["code"], "audit_field_missing")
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
