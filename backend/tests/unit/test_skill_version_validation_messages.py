"""Stored validation messages for a new skill version."""
import unittest

from app.services.skill_service import stored_validation_messages


class StoredValidationMessagesTests(unittest.TestCase):
    def test_validated_workflow_without_messages_is_clean(self):
        # A copied, valid flow must not show a stray "not compiled" banner.
        self.assertEqual(stored_validation_messages([]), [])

    def test_unvalidated_version_is_not_compiled(self):
        self.assertEqual(stored_validation_messages(None), ["not compiled"])

    def test_validation_findings_are_kept(self):
        finding = {"code": "node_missing", "message": "缺少输出", "node_id": "n1"}
        self.assertEqual(stored_validation_messages([finding]), [finding])


if __name__ == "__main__":
    unittest.main()
