from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _snapshot():
    return {
        "schema_version": "case_context_snapshot_v1",
        "source": "synthetic_eval",
        "case_id": "synthetic-case-1",
        "case_version": 1,
        "patient_context": {"age": 72, "sex": "F"},
        "patient_facts": {"medication": "omeprazole"},
        "clinical_facts": {"diagnosis": "gerd"},
        "documents": [{"doc_id": "doc-1", "title": "synthetic summary", "kind": "summary"}],
        "warnings": ["synthetic fixture"],
    }


class TestToolRuntimeCaseContextTool(unittest.TestCase):
    def test_sections_return_context_without_db(self):
        from app.services.tool_runtime.case_context_tool import build_read_case_context_runtime_tool

        executor = build_read_case_context_runtime_tool(_snapshot()).build_executor(None, None)

        all_payload = executor({"section": "all"}).payload
        facts_payload = executor({"section": "patient_facts"}).payload
        docs_payload = executor({"section": "documents"}).payload

        self.assertTrue(all_payload["ok"])
        self.assertEqual(all_payload["context"]["patient_context"]["age"], 72)
        self.assertEqual(facts_payload["context"], {"medication": "omeprazole"})
        self.assertEqual(docs_payload["context"][0]["doc_id"], "doc-1")
        self.assertNotIn("raw_text", docs_payload["context"][0])

    def test_invalid_section_is_recoverable_payload(self):
        from app.services.tool_runtime.case_context_tool import build_read_case_context_runtime_tool

        executor = build_read_case_context_runtime_tool(_snapshot()).build_executor(None, None)
        payload = executor({"section": "raw_pdf"}).payload

        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "case_context_section_invalid")

    def test_trace_redaction_keeps_keys_not_values(self):
        from app.services.tool_runtime.case_context_tool import (
            build_read_case_context_runtime_tool,
            redact_read_case_context_trace_payload,
        )

        executor = build_read_case_context_runtime_tool(_snapshot()).build_executor(None, None)
        payload = executor({"section": "all"}).payload
        redacted = redact_read_case_context_trace_payload(payload)

        self.assertTrue(redacted["context_redacted"])
        self.assertEqual(redacted["patient_context_keys"], ["age", "sex"])
        self.assertEqual(redacted["patient_fact_keys"], ["medication"])
        self.assertEqual(redacted["clinical_fact_keys"], ["diagnosis"])
        self.assertEqual(redacted["doc_count"], 1)
        self.assertNotIn("omeprazole", str(redacted))
        self.assertNotIn("gerd", str(redacted))


if __name__ == "__main__":
    unittest.main()
