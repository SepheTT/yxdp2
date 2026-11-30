from __future__ import annotations

import base64
import os
import unittest
from dataclasses import replace
from unittest.mock import patch

import httpx
import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.api import deps
from app.api.v1 import filex, users
from app.core.config import get_settings
from app.core.database_pg import init_pg_tables
from app.llm.key_manager import get_key_manager, reset_key_manager_cache
from app.services import filex_binding_service
from app.services.auth_service import create_api_token, create_jwt
from app.services.menu_service import ensure_default_menus
from tests.support.pg_temp_schema import set_up_temp_pg_schema


class FilexBindingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix="filex_binding")

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "AUTH_DEBUG_MODE": "false",
            "FILEX_API_BASE_URL": "https://filex.test/base/",
            "JWT_SECRET": "synthetic-jwt-key-for-filex-tests-only",
            "SETTINGS_ENCRYPTION_KEY": base64.b64encode(b"x" * 32).decode(),
        }))
        get_settings.cache_clear()
        reset_key_manager_cache()
        self.addCleanup(get_settings.cache_clear)
        self.addCleanup(reset_key_manager_cache)
        self.conn = psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.conn.execute("DELETE FROM user_api_tokens")
        self.conn.execute("DELETE FROM users")
        for user_id, role in (("test-admin", "admin"), ("test-a", "member"), ("test-b", "viewer")):
            self.conn.execute(
                "INSERT INTO users (user_id, username, password_hash, role, created_at, updated_at) "
                "VALUES (%s, %s, 'unused', %s, '', '')",
                (user_id, user_id, role),
            )
        self.conn.commit()
        self.admin = self.headers("test-admin", "admin")
        self.a = self.headers("test-a", "member")
        self.b = self.headers("test-b", "viewer")
        app = FastAPI()
        app.include_router(filex.router, prefix="/api/v1")
        app.include_router(users.router, prefix="/api/v1")
        app.dependency_overrides[deps.get_db] = self.db
        self.client = self.enterContext(TestClient(app))
        self.credential_url = "/api/v1/auth/filex-credential"
        self.binding_url = "/api/v1/users/test-a/filex-binding"
        self.filex_user_id = 42
        self.filex_status = 200
        self.filex_kind = "user"
        self.probes = []
        real_httpx_client = httpx.Client
        self.remote_client = self.enterContext(patch.object(
            filex_binding_service.httpx, "Client",
            side_effect=lambda **options: real_httpx_client(transport=httpx.MockTransport(self.filex_reply), **options),
        ))

    @staticmethod
    def headers(user_id, role):
        return {"Authorization": f"Bearer {create_jwt(user_id, role, user_id)}"}

    def db(self):
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def filex_reply(self, request):
        self.probes.append(request)
        if request.url.path in {"/api/auth/me", "/base/api/auth/me"}:
            return httpx.Response(self.filex_status, json={"user": {"id": self.filex_user_id}}, headers={
                "Set-Cookie": "unexpected=ignored; Path=/",
                "Location": "https://another.test/",
            })
        if request.url.path in {"/api/files/capabilities", "/base/api/files/capabilities"}:
            return httpx.Response(200, json={"caller_kind": self.filex_kind})
        self.fail("FileX probe followed an unexpected route")

    def put(self, token="synthetic-filex-token", *, headers=None):
        return self.client.put(self.binding_url, headers=headers or self.admin, json={"token": token})

    def assert_no_store_status(self, response, status):
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers.get("cache-control"), "no-store")

    def test_default_uses_the_saas_origin_hostname(self):
        origin_cases = (
            ("development", "http://localhost:3000", "http://localhost:5173"),
            ("production", "https://saas.test:8443", "https://saas.test:8134"),
            ("production", "https://[::1]:8443", "https://[::1]:8134"),
        )
        for environment, origin, expected in origin_cases:
            with self.subTest(origin=origin), patch.dict(os.environ, {"APP_ENV": environment}), patch.object(
                filex_binding_service,
                "get_settings",
                return_value=replace(get_settings(), filex_api_base_url="", cors_allow_origins=(origin,)),
            ):
                self.probes.clear()
                self.assert_no_store_status(self.put(headers={**self.admin, "Origin": origin}), 200)
                self.assertEqual([str(probe.url) for probe in self.probes], [
                    f"{expected}/api/auth/me",
                    f"{expected}/api/files/capabilities",
                ])

    def test_default_never_sends_the_token_to_an_untrusted_origin(self):
        with patch.object(filex_binding_service, "get_settings", return_value=replace(
            get_settings(), filex_api_base_url="", cors_allow_origins=("*", "http://localhost:3000"),
            cors_allow_origin_regex=".*",
        )):
            for origin in (None, "https://other.test", "http://localhost:9000"):
                headers = {**self.admin, "Host": "localhost:3000", "X-Forwarded-Host": "localhost:3000"}
                if origin:
                    headers["Origin"] = origin
                self.assert_no_store_status(self.put(headers=headers), 503)
            self.assertEqual(self.probes, [])

    def test_only_authenticated_owner_reads_an_encrypted_binding(self):
        self.assert_no_store_status(self.client.get(self.credential_url), 401)
        self.assert_no_store_status(self.client.get(self.credential_url, headers=self.a), 404)
        response = self.put(headers={**self.admin, "Origin": "https://other.test"})
        self.assert_no_store_status(response, 200)
        self.assertEqual(response.json()["data"], {"has_filex_binding": True})
        self.assertEqual([probe.url.path for probe in self.probes], ["/base/api/auth/me", "/base/api/files/capabilities"])
        self.assertEqual({probe.url.host for probe in self.probes}, {"filex.test"})
        for probe in self.probes:
            self.assertNotIn("cookie", probe.headers)
            self.assertNotIn("authorization", probe.headers)
            self.assertEqual(probe.headers["X-Filex-Token"], "synthetic-filex-token")
        self.remote_client.assert_called_once_with(timeout=5, follow_redirects=False, trust_env=False)
        stored = self.conn.execute("SELECT * FROM user_filex_bindings").fetchone()
        self.conn.commit()
        self.assertEqual((stored["user_id"], stored["filex_user_id"], stored["filex_token_id"]), ("test-a", 42, None))
        self.assertNotIn("synthetic-filex-token", stored["encrypted_token"])
        self.assertEqual(get_key_manager().decrypt(stored["encrypted_token"]), "synthetic-filex-token")

        response = self.client.get(self.credential_url, headers=self.a, params={"user_id": "test-b"})
        self.assert_no_store_status(response, 200)
        self.assertEqual(response.json()["data"], {"token": "synthetic-filex-token"})
        self.assert_no_store_status(self.client.get(self.credential_url, headers=self.b, params={"user_id": "test-a"}), 404)
        self.assert_no_store_status(self.client.get(self.credential_url, headers=self.admin), 404)
        listed = self.client.get("/api/v1/users", headers=self.admin)
        self.assertEqual({row["user_id"]: row["has_filex_binding"] for row in listed.json()["data"]["items"]}, {
            "test-admin": False, "test-a": True, "test-b": False,
        })
        self.assertNotIn("encrypted_token", listed.text)
        self.assertNotIn("synthetic-filex-token", listed.text)

        for _ in range(2):
            removed = self.client.delete(self.binding_url, headers=self.admin)
            self.assert_no_store_status(removed, 200)
            self.assertEqual(removed.json()["data"], {"has_filex_binding": False})
        self.assert_no_store_status(self.client.get(self.credential_url, headers=self.a), 404)

    def test_refusals_do_not_disclose_or_replace_the_saved_token(self):
        self.assert_no_store_status(self.put(), 200)
        _, api_token = create_api_token(self.conn, "test-admin")
        self.conn.commit()
        api_headers = {"Authorization": f"Bearer {api_token}"}
        self.assert_no_store_status(self.client.get(self.credential_url, headers=api_headers), 401)
        self.assert_no_store_status(self.put(headers=api_headers), 401)
        self.assert_no_store_status(self.client.delete(self.binding_url, headers=api_headers), 401)
        self.assert_no_store_status(self.put(headers=self.a), 403)
        with patch.object(deps, "get_settings", return_value=replace(get_settings(), auth_debug_mode=True)):
            debug_headers = {"X-User-Id": "test-admin"}
            self.assert_no_store_status(self.client.get(self.credential_url, headers=debug_headers), 401)
            self.assert_no_store_status(self.put(headers=debug_headers), 401)

        token = "synthetic-new-token"
        self.filex_status = 401
        self.assert_no_store_status(self.put(token), 400)
        self.filex_status = 200
        self.filex_kind = "app"
        self.assert_no_store_status(self.put(token), 400)
        self.filex_kind = "user"
        for invalid_id in (None, True, "42", 0, -1, 2**63):
            with self.subTest(invalid_id=invalid_id):
                self.filex_user_id = invalid_id
                self.assert_no_store_status(self.put(token), 502)
        self.filex_status = 302
        self.assert_no_store_status(self.put(token), 502)
        bad = "synthetic-token\nnever-echo"
        response = self.put(bad)
        self.assert_no_store_status(response, 422)
        self.assertNotIn("never-echo", response.text)
        response = self.client.put(self.binding_url, headers=self.admin, json={"token": token, "filex_user_id": 44})
        self.assert_no_store_status(response, 422)
        self.assertEqual(self.client.get(self.credential_url, headers=self.a).json()["data"]["token"], "synthetic-filex-token")

        self.filex_status = 200
        self.filex_user_id = 2**63 - 1
        self.assert_no_store_status(self.put(token), 200)
        self.assertEqual(self.client.get(self.credential_url, headers=self.a).json()["data"]["token"], token)

    def test_startup_upgrades_legacy_schema_without_replacing_existing_binding(self):
        old_token = "synthetic-legacy-filex-token"
        self.conn.execute("ALTER TABLE user_filex_bindings ALTER COLUMN filex_token_id SET NOT NULL")
        self.conn.execute(
            "INSERT INTO user_filex_bindings (user_id, filex_user_id, filex_token_id, encrypted_token) "
            "VALUES ('test-a', 37, 12, %s)",
            (get_key_manager().encrypt(old_token),),
        )
        self.conn.commit()

        for _ in range(2):
            init_pg_tables()
        response = self.client.get(self.credential_url, headers=self.a)
        self.assert_no_store_status(response, 200)
        self.assertEqual(response.json()["data"], {"token": old_token})
        self.assertEqual(self.conn.execute("SELECT filex_token_id FROM user_filex_bindings").fetchone()["filex_token_id"], 12)
        self.conn.commit()

        self.assert_no_store_status(self.put(), 200)
        row = self.conn.execute("SELECT filex_user_id, filex_token_id FROM user_filex_bindings").fetchone()
        self.assertEqual(row, {"filex_user_id": 42, "filex_token_id": None})
        self.conn.commit()

    def test_menu_seed_positions_and_grants_are_idempotent(self):
        ensure_default_menus(self.conn)
        menu_id = "nav.office_documents"

        def roots():
            rows = self.conn.execute("SELECT menu_id FROM app_menus WHERE parent_id IS NULL ORDER BY sort_order, name").fetchall()
            return [row["menu_id"] for row in rows]

        def roles():
            rows = self.conn.execute("SELECT role_id FROM app_role_menus WHERE menu_id=%s", (menu_id,)).fetchall()
            return {row["role_id"] for row in rows}

        self.assertEqual(roots()[roots().index("nav.knowledge") + 1], menu_id)
        self.assertEqual(roles(), {"admin", "member", "viewer"})
        self.conn.execute("DELETE FROM app_menus WHERE menu_id=%s", (menu_id,))
        self.conn.execute("UPDATE app_menus SET sort_order=7 WHERE menu_id='nav.management'")
        ensure_default_menus(self.conn)
        self.assertEqual(roots()[roots().index("nav.knowledge") + 1], menu_id)
        self.assertEqual(roles(), {"admin", "member", "viewer"})

        self.conn.execute("UPDATE app_menus SET sort_order=0 WHERE menu_id=%s", (menu_id,))
        self.conn.execute("DELETE FROM app_role_menus WHERE menu_id=%s AND role_id='viewer'", (menu_id,))
        ensure_default_menus(self.conn)
        self.assertEqual(roots()[0], menu_id)
        self.assertEqual(roles(), {"admin", "member"})
        self.conn.rollback()
