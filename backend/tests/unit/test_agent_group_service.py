"""Pure checks for agent-group owner scoping and ordered member replacement; no database."""
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.schemas.auth import CurrentUser
from app.services import agent_group_service as service


def user(user_id="u1", role="member"):
    return CurrentUser(user_id=user_id, role=role, display_name="x", auth_method="debug")


class AgentGroupServiceTests(unittest.TestCase):
    def test_list_scopes_to_owner_and_normal_groups(self):
        with patch.object(service, "fetch_one", return_value={"n": 0}), \
                patch.object(service, "fetch_all", return_value=[]) as query:
            service.list_groups(None, user(), name=" 药 ", status=2, page=2, page_size=10)
        sql, params = query.call_args.args[1], query.call_args.args[2]
        self.assertIn("g.created_by = %s", sql)
        self.assertIn("g.deleted_at IS NULL", sql)
        self.assertEqual(params, ("u1", 0, "%药%", 2, 10, 10))

    def test_other_users_group_is_not_found_even_for_admin(self):
        with patch.object(service, "fetch_one", return_value=None), patch.object(service, "execute") as write:
            with self.assertRaises(HTTPException) as missing:
                service.delete_group(None, user("boss", "admin"), "g1")
        self.assertEqual(missing.exception.status_code, 404)
        write.assert_not_called()

    def test_update_replaces_members_in_given_order_without_duplicates(self):
        group = {"id": "g1", "name": "n", "description": "", "status": 1, "type": 0}
        with patch.object(service, "fetch_one", return_value=group), \
                patch.object(service, "fetch_all", return_value=[]), \
                patch.object(service, "execute") as write:
            service.save_group(None, user(), {"name": " 组 ", "description": "", "status": 2,
                                              "agent_ids": ["b", "a", "b", " "]}, "g1")
        statements = [(c.args[1].split()[0], c.args[2]) for c in write.call_args_list]
        self.assertEqual(statements[0], ("UPDATE", ("组", "", 2, "g1")))
        self.assertEqual(statements[1], ("DELETE", ("g1",)))
        self.assertEqual([p for kind, p in statements[2:]], [("g1", "b", 0, "u1"), ("g1", "a", 1, "u1")])


if __name__ == "__main__":
    unittest.main()
