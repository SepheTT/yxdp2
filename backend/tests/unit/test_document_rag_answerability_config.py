from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.core.config import (
    _VALID_DOCUMENT_RAG_ANSWERABILITY_RUNTIME_MODES,
    _VALID_DOCUMENT_RAG_PROSE_RESPONSE_MODES,
    _VALID_DOCUMENT_RAG_STRUCTURAL_QA_MODES,
    _validated_enum_env,
)


class DocumentRagAnswerabilityConfigTests(unittest.TestCase):
    def test_prose_response_mode_defaults_and_fails_safe_to_legacy(self) -> None:
        for value in (None, "", "unknown"):
            with self.subTest(value=value), patch.dict(os.environ, {}, clear=False):
                if value is None:
                    os.environ.pop("DOCUMENT_RAG_PROSE_RESPONSE_MODE", None)
                else:
                    os.environ["DOCUMENT_RAG_PROSE_RESPONSE_MODE"] = value
                self.assertEqual(
                    _validated_enum_env(
                        "DOCUMENT_RAG_PROSE_RESPONSE_MODE",
                        "legacy",
                        _VALID_DOCUMENT_RAG_PROSE_RESPONSE_MODES,
                    ),
                    "legacy",
                )

    def test_prose_response_mode_accepts_evidence_only(self) -> None:
        with patch.dict(
            os.environ,
            {"DOCUMENT_RAG_PROSE_RESPONSE_MODE": "evidence_only"},
        ):
            self.assertEqual(
                _validated_enum_env(
                    "DOCUMENT_RAG_PROSE_RESPONSE_MODE",
                    "legacy",
                    _VALID_DOCUMENT_RAG_PROSE_RESPONSE_MODES,
                ),
                "evidence_only",
            )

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

    def test_structural_qa_mode_defaults_to_off(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DOCUMENT_RAG_STRUCTURAL_QA_MODE", None)
            self.assertEqual(
                _validated_enum_env(
                    "DOCUMENT_RAG_STRUCTURAL_QA_MODE",
                    "off",
                    _VALID_DOCUMENT_RAG_STRUCTURAL_QA_MODES,
                ),
                "off",
            )

    def test_structural_qa_mode_accepts_only_three_modes(self) -> None:
        for mode in ("off", "shadow", "active"):
            with self.subTest(mode=mode), patch.dict(
                os.environ,
                {"DOCUMENT_RAG_STRUCTURAL_QA_MODE": mode},
            ):
                self.assertEqual(
                    _validated_enum_env(
                        "DOCUMENT_RAG_STRUCTURAL_QA_MODE",
                        "off",
                        _VALID_DOCUMENT_RAG_STRUCTURAL_QA_MODES,
                    ),
                    mode,
                )

    def test_structural_qa_mode_fails_closed_to_off_for_unknown_value(self) -> None:
        with patch.dict(
            os.environ,
            {"DOCUMENT_RAG_STRUCTURAL_QA_MODE": "unsafe"},
        ):
            self.assertEqual(
                _validated_enum_env(
                    "DOCUMENT_RAG_STRUCTURAL_QA_MODE",
                    "off",
                    _VALID_DOCUMENT_RAG_STRUCTURAL_QA_MODES,
                ),
                "off",
            )


if __name__ == "__main__":
    unittest.main()
