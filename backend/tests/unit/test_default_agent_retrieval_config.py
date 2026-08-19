from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import _bounded_float_env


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


if __name__ == "__main__":
    unittest.main()
