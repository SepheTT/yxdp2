from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.llm.client import _chat_completions_url, _extract_reasoning_details


class LLMClientURLTests(unittest.TestCase):
    def test_appends_v1_for_plain_base(self) -> None:
        self.assertEqual(
            _chat_completions_url("https://api.openai.com"),
            "https://api.openai.com/v1/chat/completions",
        )

    def test_respects_base_with_v1(self) -> None:
        self.assertEqual(
            _chat_completions_url("https://api.example-llm.com/v1"),
            "https://api.example-llm.com/v1/chat/completions",
        )

    def test_respects_full_chat_completions_url(self) -> None:
        self.assertEqual(
            _chat_completions_url("https://example.com/custom/chat/completions"),
            "https://example.com/custom/chat/completions",
        )

    def test_extract_reasoning_details_from_list(self) -> None:
        message = {
            "reasoning_details": [
                {"text": "step 1"},
                {"text": "step 2"},
            ]
        }
        self.assertEqual(_extract_reasoning_details(message), ["step 1", "step 2"])

    def test_extract_reasoning_details_from_string(self) -> None:
        message = {"reasoning_details": "thinking text"}
        self.assertEqual(_extract_reasoning_details(message), ["thinking text"])

    def test_extract_reasoning_details_empty(self) -> None:
        self.assertEqual(_extract_reasoning_details({}), [])


if __name__ == "__main__":
    unittest.main()
