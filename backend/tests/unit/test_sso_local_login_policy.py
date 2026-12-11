"""LOCAL（非上游）：本地登录准入策略单测（纯函数，不连库、不起服务）。

对应口径：统一登录开启后，本地用户名+密码只能作为**管理员应急通道**。
SSO 关闭时行为必须与本改动之前完全一致（任何角色都放行）。

Run: python tests/unit/test_sso_local_login_policy.py
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from app.services.sso_settings_service import SsoLoginConfig, local_login_policy  # noqa: E402


def cfg(*, enabled: bool, allow_local_admin: bool = True) -> SsoLoginConfig:
    return SsoLoginConfig(
        enabled=enabled,
        issuer="http://sso.local.test:8180/realms/hospital-demo",
        client_id="yxdp2-hospital",
        allow_local_admin=allow_local_admin,
    )


class LocalLoginPolicyTest(unittest.TestCase):
    def test_sso_disabled_allows_everyone(self) -> None:
        for role in ("admin", "member", "viewer", None, ""):
            allowed, reason = local_login_policy(cfg(enabled=False), role)
            self.assertTrue(allowed, f"SSO 关闭时 {role!r} 必须放行")
            self.assertEqual(reason, "")

    def test_sso_enabled_allows_admin_only(self) -> None:
        allowed, _ = local_login_policy(cfg(enabled=True), "admin")
        self.assertTrue(allowed)
        for role in ("member", "viewer", None, ""):
            allowed, reason = local_login_policy(cfg(enabled=True), role)
            self.assertFalse(allowed, f"SSO 开启时 {role!r} 不该能用本地登录")
            self.assertIn("统一登录", reason)

    def test_sso_enabled_with_fallback_off_rejects_even_admin(self) -> None:
        allowed, reason = local_login_policy(cfg(enabled=True, allow_local_admin=False), "admin")
        self.assertFalse(allowed)
        self.assertIn("本地登录已关闭", reason)
        # 配置层判断（不传 role）同样必须拒绝
        allowed, _ = local_login_policy(cfg(enabled=True, allow_local_admin=False))
        self.assertFalse(allowed)

    def test_config_layer_check_does_not_depend_on_role(self) -> None:
        # 第一道闸：SSO 开 + 兜底关 → 无论角色一律拒绝
        self.assertFalse(local_login_policy(cfg(enabled=True, allow_local_admin=False), "admin")[0])
        # SSO 开 + 兜底开 → 第一道闸放行（角色判断留给第二道）
        self.assertTrue(local_login_policy(cfg(enabled=True, allow_local_admin=True))[0])
        # SSO 关 → 第一道闸也放行
        self.assertTrue(local_login_policy(cfg(enabled=False))[0])

    def test_unreadable_config_fails_closed(self) -> None:
        """配置表读不出来 ⇒ 状态未知 ⇒ 按「统一登录开着」处理：本地登录只剩管理员。"""
        from app.services import sso_settings_service as svc

        original_row = svc._row
        svc._row = lambda conn: (_ for _ in ()).throw(RuntimeError("db down"))
        try:
            config = svc.resolve_sso_login_config(object())
        finally:
            svc._row = original_row

        self.assertTrue(config.config_unavailable)
        self.assertTrue(config.enabled, "状态未知时必须按开启处理（fail-closed）")
        self.assertTrue(svc.local_login_policy(config, "admin")[0], "管理员兜底仍要能用")
        for role in ("member", "viewer", ""):
            allowed, reason = svc.local_login_policy(config, role)
            self.assertFalse(allowed, f"配置不可读时 {role!r} 不该能用本地登录")
            self.assertIn("统一登录", reason)


if __name__ == "__main__":
    unittest.main(verbosity=2)
