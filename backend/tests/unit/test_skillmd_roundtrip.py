"""Tests for SKILL.md import → export round-trip consistency."""
from __future__ import annotations

import unittest
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.skills_runtime.skillmd_parser import parse_skill_md


_STANDARD_SKILL_MD = """\
---
name: File Organizer
description: Organize files in a directory by type
tags:
  - utility
author: Claude Community
---

You are a file organization assistant. When given a directory path,
analyze the files and suggest a reorganization plan.
"""


class TestImportExportRoundTrip(unittest.TestCase):
    """Verify that import → export → re-import produces consistent results."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    @patch("app.services.skill_service.get_storage")
    @patch("app.services.skill_service.get_settings")
    def test_general_skill_import_creates_correct_fields(self, mock_settings, mock_storage):
        """Standard SKILL.md imported as general_flexible with correct pack_format."""
        from pathlib import Path
        mock_settings.return_value.uploads_dir = self.root / 'uploads'
        mock_settings.return_value.storage_root = self.root
        mock_storage.return_value.save = MagicMock()

        # Parse phase
        result = parse_skill_md(_STANDARD_SKILL_MD)
        self.assertEqual(result.overrides["execution_profile"], "general_flexible")
        self.assertEqual(result.overrides["skill_name"], "File Organizer")
        self.assertEqual(result.full_content, _STANDARD_SKILL_MD)

    def test_full_content_not_truncated(self):
        """Full content is preserved without truncation (no 12000 char limit)."""
        long_body = "x" * 20000
        md = f"---\nname: Big Skill\ndescription: desc\n---\n\n{long_body}"
        result = parse_skill_md(md)
        self.assertEqual(len(result.full_content), len(md))
        self.assertIn(long_body, result.full_content)

    def test_body_excludes_frontmatter(self):
        """Body does not contain frontmatter lines."""
        result = parse_skill_md(_STANDARD_SKILL_MD)
        self.assertNotIn("name: File Organizer", result.body)
        self.assertIn("file organization assistant", result.body)

    def test_pharma_skill_body_clean(self):
        """Pharma skill body should not contain frontmatter."""
        pharma_md = """\
---
name: Stroke Review
description: 脑卒中用药审核
pharma-profile: medical_strict
pharma-review-type: stroke_medication_review
---

# 用药规则

若患者有高血压，则应监测血压。
"""
        result = parse_skill_md(pharma_md)
        self.assertTrue(result.is_pharma_skill)
        self.assertNotIn("pharma-profile", result.body)
        self.assertIn("用药规则", result.body)


class TestGeneralSkillAutoPublish(unittest.TestCase):
    """Verify general skill import sets both skill.status and version.is_published."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    @patch("app.services.skill_service.get_storage")
    @patch("app.services.skill_service.get_settings")
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service.create_skill", return_value="sk-test-id")
    @patch("app.services.skill_service.fetch_one", return_value=None)
    def test_general_import_publishes_skill_status(
        self, mock_fetch, mock_create, mock_execute, mock_settings, mock_storage,
    ):
        """_create_general_skill must UPDATE skills.status='published' in same transaction."""
        from pathlib import Path
        mock_settings.return_value.uploads_dir = self.root / 'uploads'
        mock_settings.return_value.storage_root = self.root
        mock_storage.return_value.save = MagicMock()

        from app.services.skill_service import _create_general_skill

        conn = MagicMock()
        result = _create_general_skill(
            conn, "test.md", "---\nname: T\ndescription: d\n---\nbody", None,
            {"skill_name": "T", "execution_profile": "general_flexible"},
        )

        # Check that execute was called with status='published' UPDATE
        publish_calls = [
            c for c in mock_execute.call_args_list
            if len(c.args) >= 2
            and isinstance(c.args[1], str)
            and "status = 'published'" in c.args[1]
        ]
        self.assertTrue(publish_calls, "Expected UPDATE skills SET status='published' call")


class TestExportSkillAsMd(unittest.TestCase):
    """Test export_skill_as_md with mocked DB."""

    @patch("app.services.skill_service._read_skill_md_safe")
    @patch("app.services.skill_service._read_skill_md_file_safe")
    @patch("app.services.skill_service.fetch_one")
    def test_export_prefers_skill_md_file_id(self, mock_fetch, mock_read_file, mock_read_path):
        """Export should prefer storage-backed file_id over legacy skill_md_path."""
        from app.services.skill_service import export_skill_as_md

        mock_fetch.side_effect = [
            {"skill_id": "sk1", "skill_name": "Test", "execution_profile": "general_flexible"},
            {
                "skill_version_id": "v1",
                "skill_id": "sk1",
                "is_published": 1,
                "skill_md_file_id": "file-skill-md-1",
                "skill_md_path": "/tmp/legacy.md",
                "clinical_intent": "desc",
                "logic_notes": "body",
            },
        ]
        mock_read_file.return_value = _STANDARD_SKILL_MD

        result = export_skill_as_md(MagicMock(), "sk1")
        self.assertEqual(result, _STANDARD_SKILL_MD)
        mock_read_file.assert_called_once()
        mock_read_path.assert_not_called()

    @patch("app.services.skill_service._read_skill_md_safe")
    @patch("app.services.skill_service.fetch_one")
    def test_export_reads_skill_md_path(self, mock_fetch, mock_read):
        """Export reads original from skill_md_path for bit-for-bit round-trip."""
        from app.services.skill_service import export_skill_as_md

        mock_fetch.side_effect = [
            {"skill_id": "sk1", "skill_name": "Test", "execution_profile": "general_flexible"},
            {"skill_version_id": "v1", "skill_id": "sk1", "is_published": 1,
             "skill_md_path": "/tmp/test.md", "clinical_intent": "desc",
             "logic_notes": "body"},
        ]
        mock_read.return_value = _STANDARD_SKILL_MD

        result = export_skill_as_md(MagicMock(), "sk1")
        self.assertEqual(result, _STANDARD_SKILL_MD)
        mock_read.assert_called_once_with("/tmp/test.md")

    @patch("app.services.skill_service._read_skill_md_safe")
    @patch("app.services.skill_service.fetch_one")
    def test_export_fallback_reconstructs_md(self, mock_fetch, mock_read):
        """When skill_md_path missing, reconstruct from DB metadata."""
        from app.services.skill_service import export_skill_as_md

        mock_fetch.side_effect = [
            {"skill_id": "sk1", "skill_name": "Legacy Skill",
             "execution_profile": "medical_strict",
             "applicable_review_type": "stroke_medication_review",
             "skill_category": "drug"},
            {"skill_version_id": "v1", "skill_id": "sk1", "is_published": 1,
             "skill_md_path": None, "clinical_intent": "clinical description",
             "logic_notes": "# Rules\n\nSome rules here"},
        ]

        result = export_skill_as_md(MagicMock(), "sk1")
        self.assertIn("name: Legacy Skill", result)
        self.assertIn("pharma-profile: medical_strict", result)
        self.assertIn("# Rules", result)

    @patch("app.services.skill_service.fetch_one")
    def test_export_not_found_raises(self, mock_fetch):
        """Export raises ValueError when skill not found."""
        from app.services.skill_service import export_skill_as_md

        mock_fetch.return_value = None
        with self.assertRaises(ValueError) as ctx:
            export_skill_as_md(MagicMock(), "nonexistent")
        self.assertIn("not found", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
