from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_version_resolver import (
    resolve_latest_for_authoring,
    resolve_latest_published,
    resolve_version_for_run,
)


class TestSkillVersionResolver(unittest.TestCase):
    @patch("app.services.skill_version_resolver.fetch_one")
    def test_resolve_latest_published_reads_safe_view(self, mock_fetch_one) -> None:
        mock_fetch_one.return_value = {"skill_version_id": "ver-1"}

        row = resolve_latest_published(object(), "skill-1")

        self.assertEqual(row["skill_version_id"], "ver-1")
        self.assertIn("FROM visible_skill_versions", mock_fetch_one.call_args.args[1])

    @patch("app.services.skill_version_resolver.fetch_one")
    @patch("app.services.skill_version_resolver.resolve_latest_published")
    def test_resolve_latest_for_authoring_non_owner_falls_back_to_published(
        self,
        mock_resolve_latest_published,
        mock_fetch_one,
    ) -> None:
        mock_fetch_one.return_value = {"owner_user_id": "owner-1", "updated_by": "owner-1"}
        mock_resolve_latest_published.return_value = {"skill_version_id": "ver-published"}

        row = resolve_latest_for_authoring(
            object(),
            "skill-1",
            viewer_user_id="viewer-1",
            is_admin=False,
        )

        self.assertEqual(row["skill_version_id"], "ver-published")
        mock_resolve_latest_published.assert_called_once_with(unittest.mock.ANY, "skill-1")

    @patch("app.services.skill_version_resolver.fetch_one")
    def test_resolve_latest_for_authoring_owner_reads_base_table(self, mock_fetch_one) -> None:
        mock_fetch_one.side_effect = [
            {"owner_user_id": "owner-1", "updated_by": "owner-1"},
            {"skill_version_id": "ver-latest"},
        ]

        row = resolve_latest_for_authoring(
            object(),
            "skill-1",
            viewer_user_id="owner-1",
            is_admin=False,
        )

        self.assertEqual(row["skill_version_id"], "ver-latest")
        self.assertIn("FROM skill_versions", mock_fetch_one.call_args_list[1].args[1])

    @patch("app.services.skill_version_resolver.fetch_one")
    def test_resolve_version_for_run_respects_include_draft(self, mock_fetch_one) -> None:
        mock_fetch_one.side_effect = [
            {"skill_version_id": "draft-1"},
            {"skill_version_id": "pub-1"},
        ]

        draft_row = resolve_version_for_run(object(), "draft-1", include_draft=True)
        published_row = resolve_version_for_run(object(), "pub-1", include_draft=False)

        self.assertEqual(draft_row["skill_version_id"], "draft-1")
        self.assertEqual(published_row["skill_version_id"], "pub-1")
        self.assertNotIn("is_published = 1", mock_fetch_one.call_args_list[0].args[1])
        self.assertIn("is_published = 1", mock_fetch_one.call_args_list[1].args[1])


if __name__ == "__main__":
    unittest.main()
