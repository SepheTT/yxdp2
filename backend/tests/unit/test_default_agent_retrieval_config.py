from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import (
    _bounded_float_env,
    _parse_strict_bool_env,
    _strict_bounded_int_env,
    _validate_kb_fast_release_replay,
    _validated_enum_env,
)


class DefaultAgentRetrievalConfigTests(unittest.TestCase):
    def test_invalid_and_non_finite_values_use_safe_default(self) -> None:
        for raw in ("invalid", "nan", "inf", "-inf"):
            with self.subTest(raw=raw), patch.dict(
                os.environ,
                {"TEST_DEFAULT_AGENT_TIMEOUT": raw},
            ):
                self.assertEqual(
                    _bounded_float_env(
                        "TEST_DEFAULT_AGENT_TIMEOUT",
                        8.0,
                        minimum=0.1,
                    ),
                    8.0,
                )

    def test_value_below_floor_is_clamped(self) -> None:
        with patch.dict(os.environ, {"TEST_DEFAULT_AGENT_TIMEOUT": "0"}):
            self.assertEqual(
                _bounded_float_env(
                    "TEST_DEFAULT_AGENT_TIMEOUT",
                    8.0,
                    minimum=0.1,
                ),
                0.1,
            )

    def test_fast_answer_rerank_mode_is_bounded_to_three_values(self) -> None:
        for value in ("off", "on", "auto"):
            with self.subTest(value=value), patch.dict(
                os.environ,
                {"TEST_KB_FAST_RERANK_MODE": value},
            ):
                self.assertEqual(
                    _validated_enum_env(
                        "TEST_KB_FAST_RERANK_MODE",
                        "auto",
                        {"off", "on", "auto"},
                    ),
                    value,
                )
        with patch.dict(os.environ, {"TEST_KB_FAST_RERANK_MODE": "complex"}):
            self.assertEqual(
                _validated_enum_env(
                    "TEST_KB_FAST_RERANK_MODE",
                    "auto",
                    {"off", "on", "auto"},
                ),
                "auto",
            )

    def test_fast_answer_feature_flag_is_strict_and_defaults_off(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(_parse_strict_bool_env("KB_FAST_ANSWER_ENABLED"))
        for raw, expected in (("true", True), (" TRUE ", True), ("false", False)):
            with self.subTest(raw=raw), patch.dict(
                os.environ,
                {"KB_FAST_ANSWER_ENABLED": raw},
            ):
                self.assertIs(
                    _parse_strict_bool_env("KB_FAST_ANSWER_ENABLED"),
                    expected,
                )
        for invalid in ("1", "yes", "on", "invalid"):
            with self.subTest(invalid=invalid), patch.dict(
                os.environ,
                {"KB_FAST_ANSWER_ENABLED": invalid},
            ):
                with self.assertRaisesRegex(
                    ValueError,
                    "KB_FAST_ANSWER_ENABLED must be 'true' or 'false'",
                ):
                    _parse_strict_bool_env("KB_FAST_ANSWER_ENABLED")

    def test_fast_answer_max_output_tokens_is_strictly_bounded(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                _strict_bounded_int_env(
                    "KB_FAST_MAX_OUTPUT_TOKENS",
                    2048,
                    minimum=512,
                    maximum=4096,
                ),
                2048,
            )
        for value in (512, 4096):
            with self.subTest(value=value), patch.dict(
                os.environ,
                {"KB_FAST_MAX_OUTPUT_TOKENS": str(value)},
            ):
                self.assertEqual(
                    _strict_bounded_int_env(
                        "KB_FAST_MAX_OUTPUT_TOKENS",
                        2048,
                        minimum=512,
                        maximum=4096,
                    ),
                    value,
                )
        for invalid in ("511", "4097", "invalid", "1.5"):
            with self.subTest(invalid=invalid), patch.dict(
                os.environ,
                {"KB_FAST_MAX_OUTPUT_TOKENS": invalid},
            ):
                with self.assertRaisesRegex(ValueError, "between 512 and 4096"):
                    _strict_bounded_int_env(
                        "KB_FAST_MAX_OUTPUT_TOKENS",
                        2048,
                        minimum=512,
                        maximum=4096,
                    )

    def test_release_replay_is_default_off_and_requires_explicit_model_version(self) -> None:
        from types import SimpleNamespace

        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(
                _parse_strict_bool_env(
                    "KB_FAST_VALIDATED_REPLAY_CACHE_ENABLED",
                    False,
                )
            )
        _validate_kb_fast_release_replay(
            SimpleNamespace(
                kb_fast_validated_replay_cache_enabled=False,
                kb_fast_model_config_version="",
            )
        )
        with self.assertRaisesRegex(RuntimeError, "KB_FAST_MODEL_CONFIG_VERSION"):
            _validate_kb_fast_release_replay(
                SimpleNamespace(
                    kb_fast_validated_replay_cache_enabled=True,
                    kb_fast_model_config_version="",
                )
            )
        _validate_kb_fast_release_replay(
            SimpleNamespace(
                kb_fast_validated_replay_cache_enabled=True,
                kb_fast_model_config_version="deepseek-v4-flash-thinking-v1",
            )
        )


if __name__ == "__main__":
    unittest.main()
