from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from backend.scripts.external_insurance_appeal_smoke import (
    _create_or_reuse_exposure,
    build_multipart_body,
    contains_internal_result_key,
)


class ExternalInsuranceAppealSmokeScriptTests(unittest.TestCase):
    def test_multipart_body_contains_request_and_pdf_without_path_trust(self):
        body, content_type = build_multipart_body(
            request_payload={
                "external_skill_id": "insurance_appeal.v1",
                "input": {"input_text": "hello"},
                "options": {"mode": "production"},
            },
            file_field="case_1",
            filename="../case.pdf",
            data=b"%PDF-1.4\nbody",
        )

        self.assertIn("multipart/form-data; boundary=", content_type)
        self.assertIn(b'name="request"', body)
        self.assertIn(b"insurance_appeal.v1", body)
        self.assertIn(b"Content-Type: application/pdf", body)
        self.assertIn(b"%PDF-1.4", body)
        self.assertNotIn(json.dumps({"adapter_kind": "general_file_skill"}).encode("utf-8"), body)

    def test_internal_result_key_detector_is_recursive(self):
        self.assertTrue(contains_internal_result_key({"nested": [{"file_id": "file-1"}]}))
        self.assertTrue(contains_internal_result_key({"nested": [{"stored_path": "/tmp/private"}]}))
        self.assertTrue(contains_internal_result_key({"case_id": "case-1"}))
        self.assertTrue(contains_internal_result_key({"items": [{"_internal": "secret"}]}))
        self.assertFalse(
            contains_internal_result_key(
                {
                    "summary": "ok",
                    "items": [{"quote_text": "visible", "page_no": 1}],
                }
            )
        )

    def test_create_or_reuse_exposure_reuses_existing_active_pin_before_readiness_create(self):
        with (
            patch("backend.scripts.external_insurance_appeal_smoke.fetch_one") as mock_fetch_one,
            patch("backend.scripts.external_insurance_appeal_smoke.rotate_admin_exposure_key") as mock_rotate,
            patch("backend.scripts.external_insurance_appeal_smoke.create_admin_exposure") as mock_create,
        ):
            mock_fetch_one.return_value = {
                "exposure_id": "exposure-1",
                "external_skill_id": "insurance_appeal.v1",
                "skill_id": "skill-1",
                "skill_version_id": "version-1",
            }

            exposure, api_key = _create_or_reuse_exposure(
                object(),
                tenant_id="hospital-a",
                external_skill_id="insurance_appeal.v1",
                skill={"skill_id": "skill-1", "skill_version_id": "version-1"},
                actor_user_id="external_facade:hospital-a",
            )

        self.assertEqual(exposure["exposure_id"], "exposure-1")
        self.assertEqual(api_key, "")
        mock_create.assert_not_called()
        mock_rotate.assert_not_called()

    def test_create_or_reuse_exposure_rotates_only_when_real_run_needs_plain_key(self):
        with (
            patch("backend.scripts.external_insurance_appeal_smoke.fetch_one") as mock_fetch_one,
            patch("backend.scripts.external_insurance_appeal_smoke.rotate_admin_exposure_key") as mock_rotate,
            patch("backend.scripts.external_insurance_appeal_smoke.create_admin_exposure") as mock_create,
        ):
            mock_fetch_one.return_value = {
                "exposure_id": "exposure-1",
                "external_skill_id": "insurance_appeal.v1",
                "skill_id": "skill-1",
                "skill_version_id": "version-1",
            }
            mock_rotate.return_value = {
                "exposure": {"exposure_id": "exposure-1", "external_skill_id": "insurance_appeal.v1"},
                "api_key": {"plain_key": "ext_live_test"},
            }

            exposure, api_key = _create_or_reuse_exposure(
                object(),
                tenant_id="hospital-a",
                external_skill_id="insurance_appeal.v1",
                skill={"skill_id": "skill-1", "skill_version_id": "version-1"},
                actor_user_id="external_facade:hospital-a",
                require_plain_key=True,
            )

        self.assertEqual(exposure["exposure_id"], "exposure-1")
        self.assertEqual(api_key, "ext_live_test")
        mock_create.assert_not_called()
        mock_rotate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
