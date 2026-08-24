from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.core.config import (
    _VALID_DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODES,
    _validated_enum_env,
)


class DocumentRagAnswerabilityConfigTests(unittest.TestCase):
    def test_runtime_mode_defaults_to_legacy(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODE", None)
            self.assertEqual(
                _validated_enum_env(
                    "DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODE",
                    "legacy",
                    _VALID_DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODES,
                ),
                "legacy",
            )

    def test_runtime_mode_fails_safe_to_legacy_for_unknown_value(self) -> None:
        with patch.dict(
            os.environ,
            {"DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODE": "unsafe"},
        ):
            self.assertEqual(
                _validated_enum_env(
                    "DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODE",
                    "legacy",
                    _VALID_DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODES,
                ),
                "legacy",
            )


if __name__ == "__main__":
    unittest.main()
