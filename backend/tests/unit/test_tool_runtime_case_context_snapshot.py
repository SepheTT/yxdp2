from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _snapshot(**overrides):
    payload = {
        "schema_version": "case_context_snapshot_v1",
        "source": "synthetic_eval",
        "case_id": "synthetic-case-1",
        "case_version": 1,
        "patient_context": {"age": 72, "sex": "F"},
        "patient_facts": {"medications": ["omeprazole"]},
        "clinical_facts": {"diagnoses": ["gerd"]},
        "documents": [{"doc_id": "doc-1", "title": "synthetic summary", "kind": "summary"}],
        "warnings": [],
    }
    payload.update(overrides)
    return payload


class TestToolRuntimeCaseContextSnapshot(unittest.TestCase):
    def test_setting_defaults_off_and_env_true(self):
        from app.core.config import get_settings

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TOOL_RUNTIME_CASE_CONTEXT_ENABLED", None)
            get_settings.cache_clear()
            self.assertFalse(get_settings().tool_runtime_case_context_enabled)

        with patch.dict(os.environ, {"TOOL_RUNTIME_CASE_CONTEXT_ENABLED": "true"}, clear=False):
            get_settings.cache_clear()
            self.assertTrue(get_settings().tool_runtime_case_context_enabled)
        get_settings.cache_clear()

    def test_valid_synthetic_snapshot_normalizes(self):
        from app.services.tool_runtime.case_context_snapshot import normalize_case_context_snapshot

        result = normalize_case_context_snapshot(_snapshot())

        self.assertEqual(result["schema_version"], "case_context_snapshot_v1")
        self.assertEqual(result["source"], "synthetic_eval")
        self.assertEqual(result["patient_context"]["age"], 72)

    def test_rejects_raw_document_fields(self):
        from app.services.tool_runtime.case_context_snapshot import normalize_case_context_snapshot

        with self.assertRaisesRegex(ValueError, "forbidden_key:raw_text"):
            normalize_case_context_snapshot(_snapshot(documents=[{"doc_id": "doc-1", "raw_text": "secret"}]))

    def test_rejects_unknown_schema_source_and_oversize(self):
        from app.services.tool_runtime.case_context_snapshot import normalize_case_context_snapshot

        with self.assertRaisesRegex(ValueError, "schema_version"):
            normalize_case_context_snapshot(_snapshot(schema_version="v2"))
        with self.assertRaisesRegex(ValueError, "source_must_be_synthetic_eval"):
            normalize_case_context_snapshot(_snapshot(source="explicit_internal"))
        with self.assertRaisesRegex(ValueError, "too_large"):
            normalize_case_context_snapshot(_snapshot(patient_facts={"blob": "x" * (70 * 1024)}))

    def test_eval_normalizer_is_synthetic_only(self):
        from app.services.tool_runtime.case_context_snapshot import normalize_eval_case_context_snapshot

        self.assertIsNotNone(normalize_eval_case_context_snapshot(_snapshot()))
        with self.assertRaisesRegex(ValueError, "source_must_be_synthetic_eval"):
            normalize_eval_case_context_snapshot(_snapshot(source="explicit_internal"))


if __name__ == "__main__":
    unittest.main()
