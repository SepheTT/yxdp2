from __future__ import annotations

import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.bootstrap import INITIAL_ADMIN_PASSWORD_FILE, _seed_initial_admin


def _settings(storage_root: Path, password: str = "") -> SimpleNamespace:
    return SimpleNamespace(storage_root=storage_root, initial_admin_password=password, initial_admin_username="admin")


class InitialAdminPasswordTests(unittest.TestCase):
    def test_generated_password_goes_to_owner_only_file_not_logs(self):
        with tempfile.TemporaryDirectory() as tmp, patch("app.services.auth_service.create_user") as create:
            with self.assertLogs("app.services.bootstrap", level="WARNING") as logs:
                _seed_initial_admin(object(), _settings(Path(tmp)))
            path = Path(tmp) / INITIAL_ADMIN_PASSWORD_FILE
            password = path.read_text(encoding="utf-8").strip()
            self.assertEqual(create.call_args.kwargs["password"], password)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertTrue(any(str(path) in line for line in logs.output))
            self.assertFalse(any(password in line for line in logs.output))

    def test_configured_password_writes_no_file(self):
        with tempfile.TemporaryDirectory() as tmp, patch("app.services.auth_service.create_user") as create:
            with self.assertLogs("app.services.bootstrap", level="WARNING") as logs:
                _seed_initial_admin(object(), _settings(Path(tmp), "configured-secret"))
            self.assertEqual(create.call_args.kwargs["password"], "configured-secret")
            self.assertFalse((Path(tmp) / INITIAL_ADMIN_PASSWORD_FILE).exists())
            self.assertFalse(any("configured-secret" in line for line in logs.output))

    def test_unwritable_storage_skips_admin_instead_of_locking_out(self):
        with tempfile.TemporaryDirectory() as tmp, patch("app.services.auth_service.create_user") as create:
            blocker = Path(tmp) / "storage"
            blocker.write_text("not a directory", encoding="utf-8")
            with self.assertLogs("app.services.bootstrap", level="ERROR") as logs:
                _seed_initial_admin(object(), _settings(blocker))
            create.assert_not_called()
            self.assertTrue(any("INITIAL_ADMIN_PASSWORD" in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()
