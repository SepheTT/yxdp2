"""Regression tests for PDF-to-Word runtime bootstrap backfills."""
from __future__ import annotations

import json
import unittest

from app.core.database_pg import (
    _merge_sandbox_desired_packages_with_defaults,
    _normalize_pdf_convert_to_word_policy,
)
from app.services.sandbox_package_metadata import build_manifest_hash


class PdfWordRuntimeBackfillTests(unittest.TestCase):
    def test_desired_packages_merge_adds_pdf_runtime_deps_and_preserves_custom(self):
        merged = _merge_sandbox_desired_packages_with_defaults(
            {
                "python": ["python-docx", "custom-package==1.0", "pdf2docx"],
                "npm": ["custom-npm"],
                "manifest_hash": "sha256:old",
            }
        )

        self.assertIn("PyMuPDF==1.26.4", merged["python"])
        self.assertIn("pdf2docx==0.5.8", merged["python"])
        self.assertIn("custom-package==1.0", merged["python"])
        self.assertIn("custom-npm", merged["npm"])
        self.assertNotIn("pdf2docx", merged["python"])
        self.assertEqual(
            merged["manifest_hash"],
            build_manifest_hash(merged["python"], merged["npm"]),
        )

    def test_desired_packages_merge_preserves_existing_non_pdf_pins(self):
        merged = _merge_sandbox_desired_packages_with_defaults(
            {
                "python": ["numpy==1.26.4", "python-docx==1.1.2", "PyMuPDF==1.23.0"],
                "npm": ["docx@8.5.0"],
                "manifest_hash": "sha256:old",
            }
        )

        self.assertIn("numpy==1.26.4", merged["python"])
        self.assertNotIn("numpy", merged["python"])
        self.assertIn("python-docx==1.1.2", merged["python"])
        self.assertNotIn("python-docx", merged["python"])
        self.assertIn("docx@8.5.0", merged["npm"])
        self.assertNotIn("docx", merged["npm"])
        self.assertIn("PyMuPDF==1.26.4", merged["python"])
        self.assertNotIn("PyMuPDF==1.23.0", merged["python"])
        self.assertIn("pdf2docx==0.5.8", merged["python"])

    def test_pdf_word_policy_backfill_raises_only_low_limits(self):
        policy_json, changed = _normalize_pdf_convert_to_word_policy(
            json.dumps(
                {
                    "sandbox_image": "skill-runtime:latest",
                    "max_steps": 20,
                    "timeout_seconds": 300,
                    "allowed_paths": ["/input", "/work", "/output", "/skill"],
                }
            )
        )

        policy = json.loads(policy_json)
        self.assertTrue(changed)
        self.assertEqual(policy["max_steps"], 60)
        self.assertEqual(policy["timeout_seconds"], 600)
        self.assertEqual(policy["sandbox_image"], "skill-runtime:latest")
        self.assertEqual(policy["allowed_paths"], ["/input", "/work", "/output", "/skill"])

    def test_pdf_word_policy_backfill_does_not_lower_custom_high_limits(self):
        policy_json, changed = _normalize_pdf_convert_to_word_policy(
            json.dumps({"max_steps": 120, "timeout_seconds": 900})
        )

        policy = json.loads(policy_json)
        self.assertFalse(changed)
        self.assertEqual(policy["max_steps"], 120)
        self.assertEqual(policy["timeout_seconds"], 900)


if __name__ == "__main__":
    unittest.main()
