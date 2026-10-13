from __future__ import annotations

import unittest
from unittest.mock import patch

from app.api.v1.skills import get_skill_item
from app.schemas.auth import CurrentUser
from app.services.capability_library_service import _candidate_rows
from app.services.skill_runtime_policy import has_active_user_install


class CapabilityLibraryPermissionMatrixTests(unittest.TestCase):
    def capture(self, role: str, user_id: str = "actor"):
        with patch("app.services.capability_library_service.fetch_all", return_value=[]) as fetch:
            _candidate_rows(object(), subject={"user_id": user_id, "role": role})
        return fetch.call_args.args[1:]

    def test_member_candidate_union_is_owner_install_system_shared(self):
        query, params = self.capture("member")
        normalized = " ".join(query.split())
        self.assertIn("owner_user_id", normalized)
        self.assertIn("s.status = 'draft'", normalized)
        self.assertIn("s.status = 'published'", normalized)
        self.assertIn("skill_installs entitlement_install", normalized)
        self.assertIn("visibility_scope IN ('system', 'shared')", normalized)
        self.assertEqual(params, ("actor", "actor", "actor"))

    def test_install_owner_is_bound_to_current_user(self):
        query, params = self.capture("member", "member-a")
        self.assertIn("entitlement_install.user_id = %s", query)
        self.assertEqual(params[-1], "member-a")

    def test_viewer_candidate_set_excludes_owner_and_install_entitlements(self):
        query, params = self.capture("viewer")
        self.assertIn("s.visibility_scope IN ('system', 'shared')", query)
        self.assertNotIn("skill_installs entitlement_install", query)
        self.assertIn("s.status = 'published'", query)
        self.assertEqual(params, ())

    def test_admin_active_surface_only_includes_own_drafts(self):
        query, params = self.capture("admin", "admin-a")
        normalized = " ".join(query.split())
        self.assertIn("s.status = 'published'", normalized)
        self.assertIn("s.status = 'draft'", normalized)
        self.assertIn("owner_user_id", normalized)
        self.assertEqual(params, ("admin-a",))

    def test_archived_surface_is_owner_only_for_member(self):
        with patch("app.services.capability_library_service.fetch_all", return_value=[]) as fetch:
            _candidate_rows(
                object(),
                subject={"user_id": "member-a", "role": "member"},
                lifecycle="archived",
            )
        query, params = fetch.call_args.args[1:]
        self.assertIn("s.status = 'archived'", query)
        self.assertIn("owner_user_id", query)
        self.assertEqual(params, ("member-a",))

    def test_department_and_clinical_duties_do_not_expand_candidate_sql(self):
        with patch("app.services.capability_library_service.fetch_all", return_value=[]) as fetch:
            _candidate_rows(object(), subject={
                "user_id": "head",
                "role": "member",
                "department": "pharmacy",
                "is_department_head": True,
                "is_clinical_reviewer": True,
            })
        query = fetch.call_args.args[1]
        self.assertNotIn("department_id", query)

    def test_active_install_grants_member_skill_detail(self):
        item = {
            "skill_id": "private-skill",
            "owner_user_id": "owner",
            "updated_by": "owner",
            "visibility_scope": "user",
        }
        actor = CurrentUser(user_id="installer", role="member", display_name="Installer", auth_method="test")
        with (
            patch("app.api.v1.skills.get_skill_detail", return_value=item),
            patch("app.services.skill_access_policy.installed_published_version_id", return_value="installed"),
        ):
            result = get_skill_item("private-skill", conn=object(), current_user=actor)
        self.assertEqual(result["data"]["skill_id"], "private-skill")

    def test_inactive_or_other_user_install_does_not_match_entitlement_query(self):
        calls = []

        def fetch_one(_conn, query, params):
            calls.append((query, params))
            return None

        self.assertFalse(has_active_user_install(
            object(), "private-skill", user_id="installer", fetch_one_fn=fetch_one,
        ))
        query, params = calls[0]
        self.assertIn("status = 'active'", query)
        self.assertEqual(params, ("private-skill", "installer"))


if __name__ == "__main__":
    unittest.main()
