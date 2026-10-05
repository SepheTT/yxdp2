"""publish_version must hand the deep-agent preflight every column it reads.

Regression (2026-10-06 real end-to-end run): the publish SELECT omitted
authoring_meta_json/output_schema_json/skill_config_json, so the preflight saw
evidence_required as missing and marked every authoring-created encounter
skill runtime_status=failed right after a successful publish.
"""
import inspect
import re
import unittest

from app.services import skill_service


class PublishPreflightColumnsTests(unittest.TestCase):
    def test_publish_select_covers_every_preflight_field(self):
        preflight = inspect.getsource(skill_service._run_deep_agent_preflight)
        needed = set(re.findall(r'version\.get\("([a-z_]+)"', preflight))
        self.assertIn("authoring_meta_json", needed)
        publish = inspect.getsource(skill_service.publish_version)
        select = re.search(r"SELECT (.*?)\s+FROM skill_versions\s+WHERE skill_id = %s AND skill_version_id = %s",
                           publish, re.S).group(1)
        selected = {c.strip() for c in select.replace("\n", " ").split(",")}
        self.assertEqual(set(), needed - selected)


if __name__ == "__main__":
    unittest.main()
