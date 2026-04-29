from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.publish_gate import validate_nl_authored_publish


class TestAuthoringSourceDispatchIsVersionScoped(unittest.TestCase):
    @patch("app.services.skill_normalizer.publish_gate.fetch_one")
    def test_manual_version_returns_before_reading_skills_table(self, mock_fetch_one) -> None:
        mock_fetch_one.return_value = {"skill_id": "skill-1", "authoring_source": "manual"}

        validate_nl_authored_publish(
            object(),
            "skill-1",
            "version-1",
            user_id="member-1",
            is_admin=False,
        )

        self.assertEqual(mock_fetch_one.call_count, 1)
        self.assertIn("FROM skill_versions", mock_fetch_one.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
