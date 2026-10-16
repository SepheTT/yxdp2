from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import ANY, MagicMock, patch


class CaseReviewExposureSetupTests(unittest.TestCase):
    def test_admin_setup_uses_public_kb_binding_helper(self):
        source = (
            Path(__file__).resolve().parents[2]
            / "app/services/external_skill_exposure_admin_service.py"
        ).read_text(encoding="utf-8")

        self.assertIn("from app.services.review_service import assert_kb_bindings_ready", source)
        self.assertNotIn("import _assert_kb_bindings_ready", source)

    def test_setup_resolvable_blockers_registry_only_contains_kb_allowlist(self):
        from app.services.external_skill_exposure_admin_service import SETUP_RESOLVABLE_BLOCKERS

        self.assertEqual(SETUP_RESOLVABLE_BLOCKERS, frozenset({"CASE_REVIEW_KB_ALLOWLIST_REQUIRED"}))

    def test_require_readiness_creatable_only_resolves_case_review_kb_setup(self):
        from app.services.external_skill_exposure_admin_service import (
            ExternalExposureAdminError,
            _require_readiness_creatable,
        )

        _require_readiness_creatable(
            {
                "status": "setup_required",
                "blockers": [{"code": "CASE_REVIEW_KB_ALLOWLIST_REQUIRED", "setup_fields": ["kb_doc_ids"]}],
            },
            adapter_kind="case_review_pdf",
            runtime_options={"kb_doc_ids": ["doc-1"]},
        )

        with self.assertRaises(ExternalExposureAdminError) as ctx:
            _require_readiness_creatable(
                {
                    "status": "blocked",
                    "blockers": [{"code": "ADAPTER_NOT_IMPLEMENTED"}],
                },
                adapter_kind="case_review_pdf",
                runtime_options={"kb_doc_ids": ["doc-1"]},
            )

        self.assertEqual(ctx.exception.code, "EXPOSURE_NOT_READY")






if __name__ == "__main__":
    unittest.main()
