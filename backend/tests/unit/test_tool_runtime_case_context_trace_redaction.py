from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _preview_tool_set():
    from app.services.tool_runtime.case_context_tool import (
        READ_CASE_CONTEXT_TOOL_NAME,
        redact_read_case_context_trace_payload,
    )
    from app.services.tool_runtime.registry import RuntimeToolSet

    return RuntimeToolSet(
        schemas=[],
        executors={},
        redact_result_table={
            READ_CASE_CONTEXT_TOOL_NAME: redact_read_case_context_trace_payload,
        },
    )


class TestToolRuntimeCaseContextTraceRedaction(unittest.TestCase):
    def test_read_case_context_preview_is_redacted(self):
        from app.services.deep_agent_tool_runtime_service import _tool_result_preview_json

        preview = _tool_result_preview_json(
            _preview_tool_set(),
            "read_case_context",
            {
                "ok": True,
                "section": "all",
                "schema_version": "case_context_snapshot_v1",
                "source": "synthetic_eval",
                "context": {
                    "patient_context": {"age": 72, "sex": "F"},
                    "patient_facts": {"medication": "omeprazole"},
                    "clinical_facts": {"diagnosis": "gerd"},
                    "documents": [{"doc_id": "doc-1", "title": "synthetic summary"}],
                },
            },
        )

        self.assertIn("context_redacted", preview)
        self.assertIn("patient_context_keys", preview)
        self.assertNotIn("omeprazole", preview)
        self.assertNotIn("gerd", preview)
        self.assertNotIn("synthetic summary", preview)

    def test_other_tool_preview_keeps_existing_behavior(self):
        from app.services.deep_agent_tool_runtime_service import _tool_result_preview_json
        from app.services.tool_runtime.registry import RuntimeToolSet

        preview = _tool_result_preview_json(RuntimeToolSet(schemas=[], executors={}), "read_file", {"ok": True, "content": "visible"})

        self.assertIn("visible", preview)


if __name__ == "__main__":
    unittest.main()
