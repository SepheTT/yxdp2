from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


class GroundedDocumentDeliveryContractTests(unittest.TestCase):
    def test_dependencies_are_exactly_pinned_and_python_matches_native_floor(self):
        pyproject = (ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('requires-python = ">=3.10"', pyproject)
        self.assertIn('"firecrawl-anydoc==0.1.8"', pyproject)
        self.assertIn('"langextract==1.6.0"', pyproject)

    def test_hospital_delivery_keeps_both_capabilities_dormant(self):
        prepare = (ROOT / "scripts" / "prepare_hospital_offline_delivery.sh").read_text(encoding="utf-8")
        self.assertIn("NON_PDF_PARSER_BACKEND=legacy", prepare)
        self.assertIn("GROUNDED_EXTRACTION_ENGINE=current", prepare)
        self.assertIn('"activation_status": "disabled_pending_acceptance"', prepare)
        self.assertIn('"firecrawl-anydoc": "0.1.8"', prepare)
        self.assertIn('"langextract": "1.6.0"', prepare)

    def test_deploy_scripts_do_not_offer_python_39(self):
        for name in ("deploy.sh", "deploy-main-fast.sh"):
            script = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            self.assertNotIn("python3.9", script)

    def test_security_baseline_does_not_pin_known_cryptography_floor(self):
        pyproject = (ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('"cryptography>=46.0.7,<51"', pyproject)

    def test_build_script_matches_python_310_delivery_floor(self):
        script = (ROOT / "scripts" / "build.sh").read_text(encoding="utf-8")
        self.assertIn("sys.version_info >= (3, 10)", script)
        self.assertNotIn("需要 Python 3.9+", script)

    def test_security_receipt_keeps_activation_blocked(self):
        receipt = json.loads(
            (ROOT / "tasks" / "grounded-document-capability-security-receipt-2026-08-12.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertFalse(receipt["contains_phi"])
        self.assertEqual(receipt["dependencies"]["new_dependency_environment"]["known_vulnerability_count"], 0)
        self.assertGreater(receipt["linux_image"]["trivy"]["critical_count"], 0)
        self.assertEqual(receipt["activation_gate"]["status"], "blocked")
        self.assertFalse(receipt["activation_gate"]["formal_activation_authorized"])


if __name__ == "__main__":
    unittest.main()
