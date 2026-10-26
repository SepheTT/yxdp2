"""LOCAL（非上游）：统一登录 DB 用例 —— 配置加密/乐观锁/校验 + JIT 绑定与冲突。

需要 PostgreSQL（本地开发库即可）：`PG_DSN` 未设置时用默认开发 DSN；
连不上则整体跳过（与仓库既有 DB 用例同一风格）。

Run: python -m unittest backend.tests.unit.test_sso_identity_and_settings -v
"""
from __future__ import annotations

import json
import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import psycopg  # noqa: E402

from app.core.database import close_pool, execute, fetch_all, fetch_one, get_conn, init_pool  # noqa: E402
from app.services import sso_service as sso  # noqa: E402
from app.services.auth_service import authenticate_user, create_user  # noqa: E402
from app.services.sso_local_schema import ensure_local_sso_schema  # noqa: E402
from app.services.sso_settings_service import (  # noqa: E402
    SETTING_KEY,
    get_sso_settings,
    public_sso_status,
    resolve_sso_login_config,
    update_sso_settings,
)

DSN = os.environ.get("PG_DSN", "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review")
PROVIDER = "http://127.0.0.1:8180/realms/hospital-demo"


def _pg_available() -> bool:
    try:
        with psycopg.connect(DSN, connect_timeout=3):
            return True
    except Exception:
        return False


PG_AVAILABLE = _pg_available()


@unittest.skipUnless(PG_AVAILABLE, "PostgreSQL is required")
class SsoIdentityAndSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_pool()

    @classmethod
    def tearDownClass(cls) -> None:
        close_pool()

    def setUp(self) -> None:
        self.created_users: list[str] = []
        with get_conn() as conn:
            ensure_local_sso_schema(conn)
            self.snapshot = fetch_one(
                conn,
                "SELECT setting_value_json, updated_at, updated_by FROM system_settings WHERE setting_key = %s",
                (SETTING_KEY,),
            )
            execute(conn, "DELETE FROM system_settings WHERE setting_key = %s", (SETTING_KEY,))

    def tearDown(self) -> None:
        with get_conn() as conn:
            execute(conn, "DELETE FROM system_settings WHERE setting_key = %s", (SETTING_KEY,))
            if self.snapshot:
                execute(
                    conn,
                    """INSERT INTO system_settings(setting_key, setting_value_json, updated_at, updated_by)
                       VALUES (%s, %s, %s, %s)""",
                    (
                        SETTING_KEY,
                        self.snapshot["setting_value_json"],
                        self.snapshot["updated_at"],
                        self.snapshot.get("updated_by"),
                    ),
                )
            for user_id in self.created_users:
                execute(conn, "DELETE FROM sso_identities WHERE user_id = %s", (user_id,))
                execute(conn, "DELETE FROM users WHERE user_id = %s", (user_id,))

    # ── helpers ────────────────────────────────────────────────────
    def _save(self, conn, **overrides):
        payload = {
            "enabled": False,
            "app_base_url": "http://127.0.0.1:3000",
            "issuer": PROVIDER,
            "client_id": "yxdp2-hospital",
            "client_secret": "s3cr3t-value-xyz",
            "jit_enabled": True,
            "jit_default_role": "viewer",
            "allow_local_admin": True,
            "version": 0,
            "updated_by": "tester",
        }
        payload.update(overrides)
        return update_sso_settings(conn, **payload)

    def _claims(self, *, username=None, sub=None, name="张三", dept=None):
        claims = {
            "sub": sub or str(uuid.uuid4()),
            "preferred_username": username or f"sso_t_{uuid.uuid4().hex[:8]}",
            "name": name,
        }
        if dept:
            # 上游即使发了 dept_code，本系统也**不采纳**（决策 2026-10-02）：
            # 科室是「能看什么」的属性，权威在本系统自己的组织架构。
            claims["dept_code"] = dept
        return claims

    def _jit(self, conn, claims, *, jit_enabled=True):
        user = sso.authenticate_identity(
            conn,
            provider=PROVIDER,
            claims=claims,
            jit_enabled=jit_enabled,
            jit_default_role="viewer",
        )
        self.created_users.append(user["user_id"])
        return user

    # ── 本地表 ─────────────────────────────────────────────────────
    def test_local_schema_is_idempotent(self) -> None:
        with get_conn() as conn:
            ensure_local_sso_schema(conn)
            ensure_local_sso_schema(conn)
            row = fetch_one(
                conn,
                """SELECT COUNT(*) AS n FROM information_schema.columns
                   WHERE table_name = 'sso_identities'""",
            )
            self.assertEqual(int(row["n"]), 6, "sso_identities 应有 6 列（含登出用的 last_id_token）")

    # ── 换环境：issuer 变了，历史绑定要跟着迁移 ─────────────────────
    def test_issuer_change_remaps_previous_issuer_bindings_only(self) -> None:
        """管理员把「统一登录服务地址」改成新环境时，旧地址下的绑定要迁到新地址。

        否则换 IP / 换域名后，所有人（含事先登记的应急超管）都会被判成新身份、
        被 JIT 建成影子账号 —— 2026-10-04 在医院服务器上实测踩过。
        用 .invalid 域名，避免碰到真实数据。
        """
        old = "http://dev-old.invalid/realms/hospital-demo"
        other = "http://other-idp.invalid/realms/other"
        new = "http://new-host.invalid/realms/hospital-demo"
        with get_conn() as conn:
            # 先落一条"旧地址"的配置（等价于交付包里带的开发机配置）
            self._save(conn, issuer=old)
            mine = self._jit(conn, self._claims(username=f"sso_remap_{uuid.uuid4().hex[:8]}"))
            execute(conn, "UPDATE sso_identities SET provider = %s WHERE user_id = %s", (old, mine["user_id"]))
            # 另一套 IdP 的绑定，不该被这次迁移影响
            foreign = self._jit(conn, self._claims(username=f"sso_other_{uuid.uuid4().hex[:8]}"))
            execute(conn, "UPDATE sso_identities SET provider = %s WHERE user_id = %s", (other, foreign["user_id"]))

            # 管理员在页面上把地址改成新环境（乐观锁版本 +1）
            self._save(conn, issuer=new, version=1)

            rows = {
                row["user_id"]: row["provider"]
                for row in fetch_all(
                    conn,
                    "SELECT user_id, provider FROM sso_identities WHERE user_id IN (%s, %s)",
                    (mine["user_id"], foreign["user_id"]),
                )
            }
            self.assertEqual(rows[mine["user_id"]], new, "旧地址下的绑定应迁到新地址")
            self.assertEqual(rows[foreign["user_id"]], other, "别的 IdP 的绑定不能被误迁")

    def test_issuer_unchanged_keeps_bindings(self) -> None:
        old = "http://same-host.invalid/realms/hospital-demo"
        with get_conn() as conn:
            self._save(conn, issuer=old)
            user = self._jit(conn, self._claims(username=f"sso_same_{uuid.uuid4().hex[:8]}"))
            execute(conn, "UPDATE sso_identities SET provider = %s WHERE user_id = %s", (old, user["user_id"]))
            self._save(conn, issuer=old, version=1)  # 再存一次同样的地址
            row = fetch_one(conn, "SELECT provider FROM sso_identities WHERE user_id = %s", (user["user_id"],))
            self.assertEqual(row["provider"], old)

    # ── 配置：加密 / 不回显 / 校验 / 乐观锁 ────────────────────────
    def test_secret_is_encrypted_at_rest_and_never_echoed(self) -> None:
        with get_conn() as conn:
            self._save(conn)
            raw = fetch_one(
                conn,
                "SELECT setting_value_json FROM system_settings WHERE setting_key = %s",
                (SETTING_KEY,),
            )
            stored = json.loads(raw["setting_value_json"])
            self.assertNotIn("s3cr3t-value-xyz", raw["setting_value_json"])
            self.assertTrue(stored["client_secret_cipher"])
            self.assertNotIn("client_secret", stored)

            view = get_sso_settings(conn)
            self.assertNotIn("s3cr3t-value-xyz", json.dumps(view, ensure_ascii=False))
            self.assertTrue(view["client_secret_configured"])
            self.assertEqual(view["missing_fields"], [])
            self.assertEqual(view["redirect_uri"], "http://127.0.0.1:3000/auth/sso/callback")
            self.assertEqual(view["post_logout_redirect_uri"], "http://127.0.0.1:3000/login")

            resolved = resolve_sso_login_config(conn)
            self.assertEqual(resolved.client_secret, "s3cr3t-value-xyz")
            self.assertEqual(resolved.scopes, "openid sso-identity")

    def test_secret_can_be_kept_without_resending_it(self) -> None:
        with get_conn() as conn:
            first = self._save(conn)
            kept = self._save(conn, client_secret="", version=first["version"])
            self.assertTrue(kept["client_secret_configured"])
            self.assertEqual(resolve_sso_login_config(conn).client_secret, "s3cr3t-value-xyz")

    def test_enabling_requires_issuer_client_and_secret(self) -> None:
        with get_conn() as conn:
            with self.assertRaises(ValueError):
                self._save(conn, enabled=True, issuer="")
            with self.assertRaises(ValueError):
                self._save(conn, enabled=True, client_secret="")
            with self.assertRaises(ValueError):
                self._save(conn, enabled=True, app_base_url="")
            with self.assertRaises(ValueError):
                self._save(conn, app_base_url="ftp://127.0.0.1:3000")
            with self.assertRaises(ValueError):
                self._save(conn, jit_default_role="admin")

    def test_optimistic_lock_rejects_stale_version(self) -> None:
        with get_conn() as conn:
            first = self._save(conn)
            self._save(conn, version=first["version"])
            with self.assertRaises(ValueError):
                self._save(conn, version=first["version"])

    def test_public_status_reflects_readiness(self) -> None:
        with get_conn() as conn:
            self.assertFalse(public_sso_status(conn)["enabled"])
            self.assertEqual(public_sso_status(conn)["reason"], "disabled")
            saved = self._save(conn)
            self.assertEqual(public_sso_status(conn)["reason"], "disabled")
            self._save(conn, enabled=True, version=saved["version"])
            status = public_sso_status(conn)
            self.assertTrue(status["enabled"])
            self.assertIn("/sso/start", status["login_url"])

    # ── 身份落地：JIT / 绑定 ───────────────────────────────────────
    def test_jit_creates_minimal_shadow_user_and_binds_subject(self) -> None:
        with get_conn() as conn:
            claims = self._claims(name="张三")
            user = self._jit(conn, claims)
            # 本地账号名 = 统一登录的登录账号（preferred_username）
            self.assertEqual(user["username"], claims["preferred_username"])
            self.assertEqual(user["display_name"], "张三")
            self.assertEqual(user["role"], "viewer")
            self.assertIsNone(user["department"])

            binding = fetch_one(
                conn,
                "SELECT user_id FROM sso_identities WHERE provider = %s AND subject = %s",
                (PROVIDER, claims["sub"]),
            )
            self.assertEqual(binding["user_id"], user["user_id"])

            again = sso.authenticate_identity(
                conn,
                provider=PROVIDER,
                claims=claims,
                jit_enabled=True,
                jit_default_role="viewer",
            )
            self.assertEqual(again["user_id"], user["user_id"], "同一 sub 第二次登录应复用同一本地账号")

            # 影子用户的口令是随机哈希：本地密码登录对它永远失败。
            with self.assertRaises(ValueError):
                authenticate_user(conn, user["username"], "anything")

            touched = fetch_one(
                conn,
                "SELECT last_login_at FROM sso_identities WHERE subject = %s",
                (claims["sub"],),
            )
            self.assertTrue(touched["last_login_at"])

    def test_jit_never_adopts_department_from_claims(self) -> None:
        """上游发了 dept_code 也不采纳：科室只由本系统管理员在用户管理里分配。"""
        with get_conn() as conn:
            user = self._jit(conn, self._claims(dept="DEPT-OR"))
            self.assertIsNone(user["department"])
            row = fetch_one(conn, "SELECT department FROM users WHERE user_id = %s", (user["user_id"],))
            self.assertIsNone(row["department"])

    def test_recreated_account_gets_suffixed_new_user_not_covered(self) -> None:
        """上游删号重建（登录账号不变、sub 变）→ **加后缀新建**，绝不覆盖旧记录。
        依据对接文档 §11.2：登录账号可能被回收复用，覆盖等于让新人继承旧人数据。
        """
        with get_conn() as conn:
            login_account = f"rebuild_{uuid.uuid4().hex[:8]}"
            first_claims = self._claims(username=login_account, name="张三")
            first = self._jit(conn, first_claims)
            self.assertEqual(first["username"], login_account)

            recreated = self._claims(username=login_account, name="张三")  # 同登录账号、新 sub
            self.assertNotEqual(recreated["sub"], first_claims["sub"])
            second = self._jit(conn, recreated)

            self.assertNotEqual(second["user_id"], first["user_id"], "必须新建，不能覆盖旧记录")
            self.assertEqual(second["username"], f"{login_account}-2")
            # 两条绑定各自独立：旧 sub 仍指向旧账号
            old_binding = fetch_one(
                conn,
                "SELECT user_id FROM sso_identities WHERE provider = %s AND subject = %s",
                (PROVIDER, first_claims["sub"]),
            )
            self.assertEqual(old_binding["user_id"], first["user_id"])
            new_binding = fetch_one(
                conn,
                "SELECT user_id FROM sso_identities WHERE provider = %s AND subject = %s",
                (PROVIDER, recreated["sub"]),
            )
            self.assertEqual(new_binding["user_id"], second["user_id"])

            # 顺序不能写反：同一 sub 再登录必须复用（走 sub 命中），不能再加后缀
            again = self._jit(conn, recreated)
            self.assertEqual(again["user_id"], second["user_id"])
            self.assertEqual(again["username"], f"{login_account}-2")

    def test_local_password_account_is_not_taken_over(self) -> None:
        """登录账号撞上**本地口令账号**时同样不覆盖：新建带后缀的影子账号。"""
        with get_conn() as conn:
            login_account = f"localonly_{uuid.uuid4().hex[:8]}"
            local_id = create_user(conn, username=login_account, password="LocalPass123", role="member")
            self.created_users.append(local_id)

            claims = self._claims(username=login_account, name="本地账号")
            user = self._jit(conn, claims)
            self.assertNotEqual(user["user_id"], local_id, "本地账号不得被接管")
            self.assertEqual(user["username"], f"{login_account}-2")
            self.assertIsNone(
                fetch_one(
                    conn,
                    "SELECT subject FROM sso_identities WHERE provider = %s AND user_id = %s",
                    (PROVIDER, local_id),
                ),
                "本地口令账号不应被写入绑定",
            )

    def test_id_token_is_remembered_for_logout_hint(self) -> None:
        """登出要带 id_token_hint（对接文档 §6）：登录时把 id_token 存下来，登出时取回。"""
        with get_conn() as conn:
            claims = self._claims(name="张三")
            user = sso.authenticate_identity(
                conn,
                provider=PROVIDER,
                claims=claims,
                jit_enabled=True,
                jit_default_role="viewer",
                id_token="header.payload.sig-1",
            )
            self.created_users.append(user["user_id"])
            self.assertEqual(
                sso.id_token_hint_for(conn, provider=PROVIDER, user_id=user["user_id"]),
                "header.payload.sig-1",
            )
            # 同一 sub 再次登录 ⇒ 复用账号并刷新 hint
            again = sso.authenticate_identity(
                conn,
                provider=PROVIDER,
                claims=claims,
                jit_enabled=True,
                jit_default_role="viewer",
                id_token="header.payload.sig-2",
            )
            self.created_users.append(again["user_id"])
            self.assertEqual(again["user_id"], user["user_id"])
            self.assertEqual(
                sso.id_token_hint_for(conn, provider=PROVIDER, user_id=user["user_id"]),
                "header.payload.sig-2",
            )
            # 别的 provider 不该取到本 provider 的 hint
            self.assertIsNone(
                sso.id_token_hint_for(conn, provider="http://other.test/realms/x", user_id=user["user_id"])
            )

    def test_post_logout_redirect_uri_is_configurable_and_keeps_trailing_slash(self) -> None:
        """登出落点可配；必须逐字符保留（Keycloak 比对登记值时末尾斜杠有意义）。"""
        with get_conn() as conn:
            view = self._save(conn, post_logout_redirect_uri="http://sso.local.test:8180/")
            self.assertEqual(view["post_logout_redirect_uri"], "http://sso.local.test:8180/")
            config = resolve_sso_login_config(conn)
            self.assertEqual(config.post_logout_redirect_uri, "http://sso.local.test:8180/")
            # 清空则回到默认推导（<对外地址>/login）
            view2 = self._save(conn, post_logout_redirect_uri="", version=view["version"])
            self.assertEqual(view2["post_logout_redirect_uri"], "http://127.0.0.1:3000/login")
            # 非法值要拒绝
            with self.assertRaises(ValueError):
                self._save(conn, post_logout_redirect_uri="sso.local.test:8180", version=view2["version"])

    def test_disabled_or_unknown_identity_is_rejected(self) -> None:
        with get_conn() as conn:
            claims = self._claims()
            user = self._jit(conn, claims)
            execute(conn, "UPDATE users SET is_active = false WHERE user_id = %s", (user["user_id"],))
            with self.assertRaises(sso.SsoError) as ctx:
                sso.authenticate_identity(
                    conn,
                    provider=PROVIDER,
                    claims=claims,
                    jit_enabled=True,
                    jit_default_role="viewer",
                )
            self.assertEqual(ctx.exception.code, "account_disabled")

            with self.assertRaises(sso.SsoError) as ctx2:
                self._jit(conn, self._claims(), jit_enabled=False)
            self.assertEqual(ctx2.exception.code, "not_provisioned")


if __name__ == "__main__":
    unittest.main(verbosity=2)
