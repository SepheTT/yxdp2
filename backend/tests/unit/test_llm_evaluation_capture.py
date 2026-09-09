from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.llm.registry_runtime import _write_evaluation_capture as write_registry_capture
from app.services.agent_model_gateway_service import (
    _evaluation_capture_path,
    _write_evaluation_capture as write_agent_capture,
)


class LLMEvaluationCaptureFixedEvidenceTests(unittest.TestCase):
    def test_agent_capture_is_disabled_without_explicit_directory(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(_evaluation_capture_path("call-1"))

    def test_agent_capture_contains_dispatch_payload_without_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"AGENT_MODEL_EVALUATION_CAPTURE_DIR": directory}, clear=False
        ):
            path = _evaluation_capture_path("call-1")
            self.assertIsNotNone(path)
            write_agent_capture(path, {"request": {"messages": [{"role": "user", "content": "hello"}]}})
            saved = json.loads(Path(path).read_text(encoding="utf-8"))
            self.assertEqual(saved["request"]["messages"][0]["content"], "hello")
            self.assertNotIn("authorization", Path(path).read_text(encoding="utf-8").lower())

    def test_registry_capture_is_opt_in_and_records_decoded_response(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"LLM_EVALUATION_CAPTURE_DIR": directory}, clear=False
        ):
            write_registry_capture(
                logical_call_id="title-1",
                attempt=0,
                request_payload={"task_name": "chat_title", "payload": {"messages": []}},
                response_payload={"choices": [{"message": {"content": "title"}}]},
            )
            files = list(Path(directory).glob("*.json"))
            self.assertEqual(len(files), 1)
            saved = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertEqual(saved["capture_point"], "registry transport payload and decoded response; not raw provider HTTP bytes")
            self.assertEqual(saved["response"]["choices"][0]["message"]["content"], "title")


if __name__ == "__main__":
    unittest.main()
