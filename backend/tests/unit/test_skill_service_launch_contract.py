from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch


class TestGeneralVersionLaunchContract(unittest.TestCase):
    def test_create_general_version_persists_normalized_launch_contract(self) -> None:
        from app.services import skill_service

        with patch.object(skill_service, "execute") as mock_execute:
            version_id = skill_service._create_general_version(
                MagicMock(),
                "skill-1",
                {
                    "launch_contract": {
                        "mode": "job",
                        "result_surface": "artifact_preview",
                        "runner_scope": "general",
                        "requires_upload": True,
                        "accepts_file_types": ["xlsx"],
                        "max_files_per_run": 1,
                        "max_file_size_mb": 50,
                    }
                },
                "/tmp/SKILL.md",
                "file-1",
                "# Skill",
                package_id="pkg-1",
            )

        self.assertTrue(version_id)
        sql = str(mock_execute.call_args.args[1])
        params = mock_execute.call_args.args[2]
        self.assertIn("launch_contract_json", sql)
        launch_contract_values = [
            item
            for item in params
            if isinstance(item, str) and '"requires_upload": true' in item
        ]
        self.assertEqual(len(launch_contract_values), 1)
        persisted = json.loads(launch_contract_values[0])
        self.assertEqual(persisted["runner_scope"], "general")
        self.assertEqual(persisted["accepts_file_types"], ["xlsx"])
        self.assertTrue(persisted["requires_upload"])


if __name__ == "__main__":
    unittest.main()
