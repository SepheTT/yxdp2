from __future__ import annotations

import logging
import unittest

from app.core import log


class ResolveLevelTest(unittest.TestCase):
    def test_named_level_is_case_insensitive(self) -> None:
        self.assertEqual(log.resolve_level("debug"), logging.DEBUG)
        self.assertEqual(log.resolve_level(" Warning "), logging.WARNING)

    def test_int_passes_through(self) -> None:
        self.assertEqual(log.resolve_level(logging.ERROR), logging.ERROR)

    def test_unknown_value_falls_back_to_info(self) -> None:
        self.assertEqual(log.resolve_level("nonsense"), logging.INFO)


class SetupLoggingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = logging.getLogger()
        self.saved_handlers = list(self.root.handlers)
        self.saved_level = self.root.level
        self.root.handlers.clear()

    def tearDown(self) -> None:
        self.root.handlers.clear()
        for handler in self.saved_handlers:
            self.root.addHandler(handler)
        self.root.setLevel(self.saved_level)

    def test_adds_single_handler_and_reuses_it(self) -> None:
        log.setup_logging("warning")
        first = list(self.root.handlers)

        log.setup_logging("error")

        self.assertEqual(self.root.handlers, first)
        self.assertEqual(self.root.level, logging.ERROR)
        self.assertIsInstance(first[0].formatter, logging.Formatter)

    def test_existing_handler_is_kept(self) -> None:
        existing = logging.NullHandler()
        self.root.addHandler(existing)

        log.setup_logging("error")

        self.assertEqual(self.root.handlers, [existing])
        self.assertEqual(self.root.level, logging.ERROR)

    def test_get_logger_returns_named_logger(self) -> None:
        self.assertIs(log.get_logger("app.demo"), logging.getLogger("app.demo"))


if __name__ == "__main__":
    unittest.main()
