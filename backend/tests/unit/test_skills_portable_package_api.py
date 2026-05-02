from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException


class TestSkillsPortablePackageApi(unittest.TestCase):
    @patch("app.api.v1.skills.export_portable_method_package")
    @patch("app.api.v1.skills.check_skill_export", return_value=None)
    @patch("app.services.skill_service.get_skill_detail")
    def test_portable_package_export_endpoint_returns_zip_response(
        self,
        mock_get_skill_detail,
        mock_check_export,
        mock_export,
    ) -> None:
        from app.api.v1.skills import export_portable_skill_package_item

        mock_get_skill_detail.return_value = {"skill_id": "skill-1", "updated_by": "user-1"}
        mock_export.return_value = SimpleNamespace(
            package_hash="sha256:abc",
            zip_bytes=lambda: b"PK\x03\x04zip",
        )

        response = export_portable_skill_package_item(
            "skill-1",
            "ver-1",
            conn=MagicMock(),
            current_user=SimpleNamespace(user_id="user-1", role="member", is_department_head=False),
        )

        self.assertEqual(response.media_type, "application/zip")
        self.assertEqual(response.body, b"PK\x03\x04zip")
        self.assertEqual(response.headers["x-portable-package-hash"], "sha256:abc")
        self.assertIn("skill-1_ver-1.skill.zip", response.headers["content-disposition"])
        mock_export.assert_called_once_with(unittest.mock.ANY, skill_id="skill-1", version_id="ver-1")
        mock_check_export.assert_called_once()

    @patch("app.api.v1.skills.check_skill_export", return_value="skill_export_forbidden")
    @patch("app.services.skill_service.get_skill_detail", return_value={"skill_id": "skill-1"})
    def test_portable_package_export_endpoint_enforces_skill_export_policy(
        self,
        mock_get_skill_detail,
        mock_check_export,
    ) -> None:
        from app.api.v1.skills import export_portable_skill_package_item

        with self.assertRaises(HTTPException) as ctx:
            export_portable_skill_package_item(
                "skill-1",
                "ver-1",
                conn=MagicMock(),
                current_user=SimpleNamespace(user_id="viewer", role="viewer", is_department_head=False),
            )

        self.assertEqual(ctx.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
