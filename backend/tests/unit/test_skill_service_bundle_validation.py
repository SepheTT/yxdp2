from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.services.skill_service import _validate_referenced_skill_scripts


class SkillServiceBundleValidationTests(unittest.TestCase):
    def test_referenced_scripts_must_exist_in_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "bundle"
            (bundle_root / "scripts").mkdir(parents=True)
            (bundle_root / "scripts" / "scan_inputs.py").write_text("print('ok')\n", encoding="utf-8")

            _validate_referenced_skill_scripts(
                object(),
                {
                    "logic_notes": "Run python3 /skill/scripts/scan_inputs.py",
                    "bundle_root_path": str(bundle_root),
                },
            )

            with self.assertRaises(ValueError) as raised:
                _validate_referenced_skill_scripts(
                    object(),
                    {
                        "logic_notes": "Run python3 /skill/scripts/validate_appeal_basis.py",
                        "bundle_root_path": str(bundle_root),
                    },
                )

        self.assertIn("referenced_skill_scripts_missing", str(raised.exception))

    def test_referenced_scripts_require_bundle_root(self) -> None:
        with self.assertRaises(ValueError) as raised:
            _validate_referenced_skill_scripts(
                object(),
                {
                    "logic_notes": "Run python3 /skill/scripts/scan_inputs.py",
                    "bundle_root_path": None,
                },
            )

        self.assertEqual(str(raised.exception), "referenced_skill_scripts_bundle_missing")


if __name__ == "__main__":
    unittest.main()
