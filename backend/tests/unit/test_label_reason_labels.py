"""Every label reason code the platform can emit has a readable Chinese label."""
from tests.support import test_env  # noqa: F401

import re
import unittest
from pathlib import Path

from app.services.label_library import REASON_LABELS
from app.services.material_blocks.label_catalog import REASONS

APP = Path(__file__).resolve().parents[2] / "app" / "services"
SOURCES = [
    APP / "material_blocks" / "label_sections.py",
    APP / "material_blocks" / "label_catalog.py",
    APP / "label_library.py",
    APP / "check_runner" / "labels.py",
    APP / "check_runner" / "basis.py",
]
PATTERNS = [
    r"reason_codes['\"]?\]?\s*=\s*\[\s*['\"]([a-z_]+)['\"]",
    r"reason_codes=\[\s*['\"]([a-z_]+)['\"]",
    r"ValueError\(['\"](label_[a-z_]+)['\"]\)",
]


class LabelReasonLabelsTests(unittest.TestCase):
    def test_every_emitted_reason_code_has_a_label(self):
        known = set(REASONS) | set(REASON_LABELS)
        emitted = set()
        for path in SOURCES:
            if path.exists():
                text = path.read_text(encoding="utf-8")
                for pattern in PATTERNS:
                    emitted |= set(re.findall(pattern, text))
        self.assertTrue(emitted, "the scan must find the emitted codes")
        self.assertEqual(sorted(emitted - known), [])


if __name__ == "__main__":
    unittest.main()
