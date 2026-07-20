from __future__ import annotations

import unittest

from app.services.agent_exposure_service import _can_read_skill


class AgentPermissionMatrixTests(unittest.TestCase):
    def test_system_and_shared_are_readable_but_user_is_owner_only(self):
        member = {"user_id": "member", "role": "member", "is_department_head": False}
        self.assertTrue(_can_read_skill({"visibility_scope": "system", "owner_user_id": "other"}, member))
        self.assertTrue(_can_read_skill({"visibility_scope": "shared", "owner_user_id": "other"}, member))
        self.assertFalse(_can_read_skill({"visibility_scope": "user", "owner_user_id": "other"}, member))
        self.assertTrue(_can_read_skill({"visibility_scope": "user", "owner_user_id": "member"}, member))

    def test_updated_by_does_not_widen_production_read_visibility(self):
        member = {"user_id": "member", "role": "member", "is_department_head": False}
        self.assertFalse(_can_read_skill({
            "visibility_scope": "user",
            "owner_user_id": None,
            "updated_by": "member",
        }, member))

    def test_department_head_read_does_not_become_agent_distribution(self):
        head = {"user_id": "head", "role": "member", "department": "pharmacy", "is_department_head": True}
        row = {"visibility_scope": "user", "owner_user_id": "other", "department_id": "pharmacy"}
        self.assertTrue(_can_read_skill(row, head))
        # Runtime authorization is still resolved separately; this helper only proves read visibility.

    def test_clinical_reviewer_field_adds_no_read_grant(self):
        reviewer = {"user_id": "reviewer", "role": "member", "is_clinical_reviewer": True, "is_department_head": False}
        self.assertFalse(_can_read_skill({"visibility_scope": "user", "owner_user_id": "other"}, reviewer))

    def test_active_install_read_grant_is_explicit_and_member_only(self):
        private = {"visibility_scope": "user", "owner_user_id": "other"}
        member = {"user_id": "member", "role": "member", "is_department_head": False}
        viewer = {"user_id": "viewer", "role": "viewer", "is_department_head": False}
        self.assertTrue(_can_read_skill(private, member, has_active_install=True))
        self.assertFalse(_can_read_skill(private, member, has_active_install=False))
        self.assertFalse(_can_read_skill(private, viewer, has_active_install=True))


if __name__ == "__main__":
    unittest.main()
