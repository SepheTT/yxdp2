from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import UploadFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.branding_service import (
    MAX_LOGO_SIZE_BYTES,
    get_public_branding,
    store_login_logo,
    update_branding_text,
)


class _Result:
    def __init__(self, row=None):
        self._row = row

    def fetchone(self):
        return self._row


class _Conn:
    def __init__(self, value=None):
        self.row = {"setting_value_json": json.dumps(value, ensure_ascii=False)} if value else None
        self.writes: list[tuple] = []

    def execute(self, query, params=()):
        if query.lstrip().upper().startswith("SELECT"):
            return _Result(self.row)
        self.writes.append(params)
        self.row = {"setting_value_json": params[1]}
        return _Result()


class _Storage:
    def __init__(self, *, fail_delete: bool = False):
        self.saved: dict[str, bytes] = {}
        self.deleted: list[str] = []
        self.fail_delete = fail_delete

    def save(self, key: str, data: bytes) -> str:
        self.saved[key] = data
        return key

    def exists(self, key: str) -> bool:
        return key in self.saved

    def delete(self, key: str) -> bool:
        if self.fail_delete:
            raise OSError("delete failed")
        self.deleted.append(key)
        self.saved.pop(key, None)
        return True

    def local_path(self, key: str) -> Path:
        return Path("/tmp") / key


class BrandingServiceTest(unittest.TestCase):
    def test_public_branding_defaults_without_setting(self):
        result = get_public_branding(_Conn())

        self.assertEqual(result["app_name"], "MedAI OS")
        self.assertEqual(result["app_subtitle"], "AI Skill Workspace")
        self.assertIsNone(result["login_logo_url"])

    def test_update_branding_text_trims_and_persists(self):
        conn = _Conn()

        result = update_branding_text(
            conn,
            app_name="  齐鲁医院药学点评系统  ",
            app_subtitle=" 医院工作台 ",
            updated_by="admin-1",
        )

        self.assertEqual(result["app_name"], "齐鲁医院药学点评系统")
        self.assertEqual(result["app_subtitle"], "医院工作台")
        self.assertEqual(conn.writes[-1][3], "admin-1")

    def test_update_branding_text_rejects_empty_app_name(self):
        with self.assertRaisesRegex(ValueError, "app_name_required"):
            update_branding_text(
                _Conn(),
                app_name="   ",
                app_subtitle=None,
                updated_by="admin-1",
            )

    def test_polluted_logo_keys_are_ignored(self):
        for key in ("../etc/passwd", "/tmp/logo.png", "uploads/logo.png"):
            result = get_public_branding(_Conn({"login_logo_storage_key": key}))
            self.assertIsNone(result["login_logo_url"])

    def test_store_login_logo_accepts_png_and_exposes_public_url(self):
        storage = _Storage()
        payload = b"\x89PNG\r\n\x1a\nfake-png"
        upload = UploadFile(filename="logo.png", file=io.BytesIO(payload))

        with patch("app.services.branding_service.get_storage", return_value=storage):
            result = store_login_logo(_Conn(), upload=upload, updated_by="admin-1")

        self.assertTrue(next(iter(storage.saved)).startswith("branding/login-logo-"))
        self.assertTrue(result["login_logo_url"].startswith("/api/v1/branding/login-logo"))

    def test_store_login_logo_rejects_empty_file(self):
        upload = UploadFile(filename="logo.png", file=io.BytesIO(b""))

        with self.assertRaisesRegex(ValueError, "logo_empty"):
            store_login_logo(_Conn(), upload=upload, updated_by="admin-1")

    def test_store_login_logo_rejects_oversized_file(self):
        upload = UploadFile(
            filename="logo.png",
            file=io.BytesIO(b"x" * (MAX_LOGO_SIZE_BYTES + 1)),
        )

        with self.assertRaisesRegex(ValueError, "logo_too_large"):
            store_login_logo(_Conn(), upload=upload, updated_by="admin-1")

    def test_store_login_logo_rejects_unknown_image_type(self):
        upload = UploadFile(filename="logo.gif", file=io.BytesIO(b"GIF89a"))

        with self.assertRaisesRegex(ValueError, "unsupported_logo_type"):
            store_login_logo(_Conn(), upload=upload, updated_by="admin-1")

    def test_store_login_logo_cleans_new_file_when_setting_write_fails(self):
        class FailingConn(_Conn):
            def execute(self, query, params=()):
                if query.lstrip().upper().startswith("SELECT"):
                    return _Result(self.row)
                raise RuntimeError("db unavailable")

        storage = _Storage()
        upload = UploadFile(filename="logo.png", file=io.BytesIO(b"\x89PNG\r\n\x1a\nfake-png"))

        with patch("app.services.branding_service.get_storage", return_value=storage):
            with self.assertRaisesRegex(RuntimeError, "db unavailable"):
                store_login_logo(FailingConn(), upload=upload, updated_by="admin-1")

        self.assertEqual(storage.saved, {})
        self.assertEqual(len(storage.deleted), 1)

    def test_store_login_logo_ignores_old_logo_delete_failure(self):
        storage = _Storage(fail_delete=True)
        storage.saved["branding/old.png"] = b"old"
        conn = _Conn({"login_logo_storage_key": "branding/old.png"})
        upload = UploadFile(filename="logo.png", file=io.BytesIO(b"\x89PNG\r\n\x1a\nfake-png"))

        with patch("app.services.branding_service.get_storage", return_value=storage):
            result = store_login_logo(conn, upload=upload, updated_by="admin-1")

        self.assertTrue(result["login_logo_url"].startswith("/api/v1/branding/login-logo"))


if __name__ == "__main__":
    unittest.main()
