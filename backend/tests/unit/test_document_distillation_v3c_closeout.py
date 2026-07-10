from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "document_distillation_v3c_closeout",
    ROOT / "scripts" / "document_distillation_v3c_closeout.py",
)
assert SPEC and SPEC.loader
closeout = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(closeout)


class DocumentDistillationV3cCloseoutTests(unittest.TestCase):
    def test_sanitizer_rejects_content_paths_api_bases_and_secrets(self) -> None:
        bad_values = [
            {"quote_excerpt": "x"},
            {"safe": "妊娠期血药浓度监测"},
            {"safe": "/Users/example/private.pdf"},
            {"safe": "https://provider.example/v1"},
            {"safe": "Bearer abcdefghijklmnopqrstuvwxyz"},
        ]
        for value in bad_values:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    closeout.validate_redacted_closeout(value)

    def test_committed_closeout_is_redacted_when_present(self) -> None:
        paths = [
            ROOT / "tasks" / "document-distillation-v3c-real-pilot-closeout-2026-07-10.json",
            ROOT / "tasks" / "document-distillation-v3c-real-pilot-closeout-2026-07-10.md",
        ]
        for path in paths:
            if not path.exists():
                continue
            value = json.loads(path.read_text(encoding="utf-8")) if path.suffix == ".json" else path.read_text(encoding="utf-8")
            closeout.validate_redacted_closeout(value)

    def test_automatic_invocation_gate_requires_real_db_audit_matches(self) -> None:
        audit_ids = [f"audit-{index}" for index in range(5)]
        self.assertTrue(closeout.final_unit_audit_complete(5, audit_ids, {"final_unit_audit_match_count": 5}))
        self.assertFalse(closeout.final_unit_audit_complete(5, audit_ids, {"final_unit_audit_match_count": 4}))


if __name__ == "__main__":
    unittest.main()
