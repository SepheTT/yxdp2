"""Tests for GET /library/skills/{skill_id}/scripts — published_version_id and NO_PUBLISHED_VERSION."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import HTTPException

from app.schemas.auth import CurrentUser

_MOCK_MEMBER = CurrentUser(user_id="u-1", role="member", display_name="Test", auth_method="test")


class TestListSkillScripts(unittest.TestCase):
    @patch("app.api.v1.library._assert_skill_access")
    @patch("app.api.v1.library._resolve_bundle_dir")
    @patch("app.api.v1.library.get_db")
    def test_scripts_response_includes_published_version_id(self, mock_db, mock_resolve, _mock_access):
        from app.api.v1.library import list_skill_scripts

        with tempfile.TemporaryDirectory() as tmpdir:
            scripts_dir = Path(tmpdir) / "scripts"
            scripts_dir.mkdir()
            (scripts_dir / "run.py").write_text("print('hello')")

            mock_resolve.return_value = {
                "version_id": "v-abc",
                "bundle_root": tmpdir,
                "scripts_dir": scripts_dir,
                "bundle_exists": True,
                "reason_code": None,
            }

            result = list_skill_scripts(
                skill_id="sk-1",
                conn=MagicMock(),
                _current_user=_MOCK_MEMBER,
            )

        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["published_version_id"], "v-abc")
        self.assertEqual(result["data"]["total"], 1)
        self.assertEqual(result["data"]["scripts"][0]["filename"], "run.py")

    @patch("app.api.v1.library._assert_skill_access")
    @patch("app.api.v1.library._resolve_bundle_dir")
    @patch("app.api.v1.library.get_db")
    def test_scripts_returns_404_for_no_published_version(self, mock_db, mock_resolve, _mock_access):
        mock_resolve.side_effect = HTTPException(status_code=404, detail="NO_PUBLISHED_VERSION")

        from app.api.v1.library import list_skill_scripts

        with self.assertRaises(HTTPException) as ctx:
            list_skill_scripts(
                skill_id="sk-1",
                conn=MagicMock(),
                _current_user=_MOCK_MEMBER,
            )

        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(ctx.exception.detail, "NO_PUBLISHED_VERSION")

    @patch("app.api.v1.library._assert_skill_access")
    @patch("app.api.v1.library._resolve_bundle_dir")
    @patch("app.api.v1.library.get_db")
    def test_scripts_returns_empty_for_no_scripts_dir(self, mock_db, mock_resolve, _mock_access):
        from app.api.v1.library import list_skill_scripts

        with tempfile.TemporaryDirectory() as tmpdir:
            # No scripts/ subdirectory
            mock_resolve.return_value = {
                "version_id": "v-def",
                "bundle_root": tmpdir,
                "scripts_dir": Path(tmpdir) / "scripts",
                "bundle_exists": True,
                "reason_code": None,
            }

            result = list_skill_scripts(
                skill_id="sk-1",
                conn=MagicMock(),
                _current_user=_MOCK_MEMBER,
            )

        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["scripts"], [])
        self.assertEqual(result["data"]["total"], 0)
        self.assertEqual(result["data"]["published_version_id"], "v-def")


if __name__ == "__main__":
    unittest.main()
