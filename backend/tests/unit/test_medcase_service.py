"""Pure checks for medcase list filters and owner-only writes; no database."""
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.schemas.auth import CurrentUser
from app.services import medcase_service as service


def user(user_id="u1", role="member"):
    return CurrentUser(user_id=user_id, role=role, display_name="x", auth_method="debug")


class MedcaseServiceTests(unittest.TestCase):
    def test_list_binds_filters_and_rejects_unknown_sort_column(self):
        rows = [{"id": "a", "userid": "u1", "platform_user_id": None}, {"id": "b", "userid": "other", "platform_user_id": None}]
        with patch.object(service, "fetch_one", return_value={"n": 2}), \
                patch.object(service, "fetch_all", return_value=rows) as query:
            result = service.list_medcases(None, user(), {"patient_name": " 张 ", "visit_type": 2, "created_to": "2026-01-02"},
                                           page=3, page_size=10, order_by="id; DROP", order_dir="asc")
        sql, params = query.call_args.args[1], query.call_args.args[2]
        self.assertIn("ORDER BY created_at ASC", sql)
        self.assertEqual(params, ("%张%", 2, "2026-01-02", 10, 20))
        self.assertEqual([r["can_edit"] for r in result["items"]], [True, False])
        self.assertEqual(result["total"], 2)

    def test_non_owner_cannot_write_but_admin_can(self):
        row = {"id": "a", "userid": "owner", "platform_user_id": None}
        with patch.object(service, "fetch_one", return_value=row), patch.object(service, "execute") as write:
            with self.assertRaises(HTTPException) as denied:
                service.delete_medcase(None, user("intruder"), "a")
            self.assertEqual(denied.exception.status_code, 403)
            write.assert_not_called()
            service.delete_medcase(None, user("boss", "admin"), "a")
            write.assert_called_once()


if __name__ == "__main__":
    unittest.main()
