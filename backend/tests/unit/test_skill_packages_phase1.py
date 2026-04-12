from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


_GENERAL_SKILL_MD = """\
---
name: General Task Skill
description: A general purpose skill
execution_profile: general_flexible
review_type: custom_review
tags: []
---

# General Task

Body content here.
"""


class TestGeneralMarkdownImportPackages(unittest.TestCase):
    @patch("app.services.skill_service.update_skill_package_materialization")
    @patch("app.services.skill_service.create_skill_package", return_value="pkg-1")
    @patch("app.services.skill_service._create_general_version", return_value="ver-1")
    @patch("app.services.skill_service._write_import_source_file", return_value=("file-1", "/tmp/skill.md"))
    @patch("app.services.skill_service.execute")
    @patch("app.services.skill_service._create_skill_with_retry", return_value=("sk-1", "general_task_demo"))
    def test_general_markdown_import_creates_package_for_owner(
        self,
        mock_create_skill,
        mock_execute,
        mock_write_source,
        mock_create_version,
        mock_create_package,
        mock_update_package,
    ) -> None:
        from app.services.skill_service import create_skill_from_markdown

        conn = MagicMock()
        result = create_skill_from_markdown(
            conn,
            file_name="demo.md",
            markdown_text=_GENERAL_SKILL_MD,
            overrides={
                "execution_profile": "general_flexible",
                "owner_user_id": "owner-1",
                "updated_by": "editor-1",
            },
        )

        self.assertEqual(result["skill_id"], "sk-1")
        self.assertEqual(result["package_id"], "pkg-1")
        mock_create_package.assert_called_once()
        self.assertEqual(mock_create_package.call_args.kwargs["owner_user_id"], "owner-1")
        self.assertEqual(mock_create_package.call_args.kwargs["materialized_skill_id"], "sk-1")
        self.assertEqual(mock_create_package.call_args.kwargs["source_type"], "upload_file")
        self.assertEqual(mock_create_version.call_args.kwargs["package_id"], "pkg-1")
        mock_update_package.assert_called_once_with(
            conn,
            "pkg-1",
            materialized_version_id="ver-1",
        )


if __name__ == "__main__":
    unittest.main()
