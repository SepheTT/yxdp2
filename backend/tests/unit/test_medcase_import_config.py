"""病案导入未配置时：普通药师看到大白话，管理员才看到配置项名。"""
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.api.v1 import medcase_import
from app.schemas.auth import CurrentUser


def user(role):
    return CurrentUser(user_id="u1", role=role, display_name="x", auth_method="debug")


class NotConfiguredMessageTests(unittest.TestCase):
    def test_member_sees_plain_message_and_admin_sees_setting_name(self):
        with patch.object(medcase_import, "_import_api_url", return_value=""):
            for role, expected, hidden in (("member", "尚未开通，请联系管理员", "MEDCASE_"),
                                           ("admin", "MEDCASE_IMPORT_API_URL", None)):
                with self.subTest(role=role), self.assertRaises(HTTPException) as raised:
                    medcase_import._require_config(user=user(role))
                self.assertEqual(raised.exception.status_code, 503)
                self.assertIn(expected, raised.exception.detail)
                if hidden:
                    self.assertNotIn(hidden, raised.exception.detail)


if __name__ == "__main__":
    unittest.main()
