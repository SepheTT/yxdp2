"""LOCAL（非上游）：统一登录纯逻辑单测 —— PKCE / state / 流程 cookie / id_token 校验。

不连数据库、不连统一登录：JWKS 用本进程生成的 RSA 私钥旁路，
真实网络行为由 curl 端到端脚本覆盖。

Run: python -m unittest backend.tests.unit.test_sso_service -v
"""
from __future__ import annotations

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import jwt  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.services import sso_service as sso  # noqa: E402

ISSUER = "http://127.0.0.1:8180/realms/hospital-demo"
CLIENT_ID = "yxdp2-hospital"
KID = "test-key-1"


class _FakeSigningKey:
    def __init__(self, key):
        self.key = key


class _FakeJwksClient:
    def __init__(self, public_key):
        self._key = public_key

    def get_signing_key_from_jwt(self, token):  # noqa: ARG002
        return _FakeSigningKey(self._key)


class SsoPureLogicTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.public_key = cls.private_key.public_key()
        cls.public_pem = cls.public_key.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        sso.clear_caches()

    def _sign(self, *, nonce="n-1", aud=CLIENT_ID, iss=ISSUER, exp_offset=600):
        now = int(time.time())
        return jwt.encode(
            {
                "sub": "b1c2d3",
                "preferred_username": "test001",
                "name": "张三",
                "aud": aud,
                "iss": iss,
                "iat": now,
                "exp": now + exp_offset,
                "nonce": nonce,
            },
            self.private_key,
            algorithm="RS256",
            headers={"kid": KID},
        )

    # ── PKCE / 随机串 ──────────────────────────────────────────────
    def test_pkce_is_s256_and_verifier_is_long_enough(self) -> None:
        verifier, challenge = sso.make_pkce()
        self.assertGreaterEqual(len(verifier), 43)
        self.assertLessEqual(len(verifier), 128)
        self.assertNotIn("=", verifier)
        self.assertNotIn("=", challenge)
        self.assertEqual(challenge, sso._b64url(__import__("hashlib").sha256(verifier.encode()).digest()))

    def test_state_and_nonce_are_unique(self) -> None:
        states = {sso.new_state() for _ in range(50)}
        self.assertEqual(len(states), 50)
        self.assertTrue(all(len(s) >= 20 for s in states))

    def test_build_authorize_url_carries_pkce_state_and_nonce(self) -> None:
        url = sso.build_authorize_url(
            discovery={"authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth"},
            client_id=CLIENT_ID,
            redirect_uri="http://127.0.0.1:3000/auth/sso/callback",
            scopes="openid sso-identity",
            state="st-1",
            nonce="n-1",
            code_challenge="ch-1",
        )
        self.assertIn("code_challenge_method=S256", url)
        self.assertIn("code_challenge=ch-1", url)
        self.assertIn("state=st-1", url)
        self.assertIn("nonce=n-1", url)
        self.assertIn("response_type=code", url)
        self.assertIn("scope=openid+sso-identity", url)

    # ── 站内跳转 ───────────────────────────────────────────────────
    def test_safe_next_path_rejects_external_targets(self) -> None:
        self.assertEqual(sso.safe_next_path("/chat?x=1"), "/chat?x=1")
        self.assertEqual(sso.safe_next_path("//evil.example/cb"), "/")
        self.assertEqual(sso.safe_next_path("http://evil.example"), "/")
        self.assertEqual(sso.safe_next_path("\\\\evil"), "/")
        self.assertEqual(sso.safe_next_path(None), "/")
        self.assertEqual(sso.safe_next_path("/" + "a" * 600), "/")

    # ── 流程 cookie ───────────────────────────────────────────────
    def test_flow_cookie_round_trip(self) -> None:
        token = sso.encode_flow("st-1", "verifier-1", "n-1", "/chat")
        flow = sso.decode_flow(token)
        self.assertEqual(flow["purpose"], sso.FLOW_PURPOSE)
        self.assertEqual(flow["state"], "st-1")
        self.assertEqual(flow["verifier"], "verifier-1")
        self.assertEqual(flow["nonce"], "n-1")
        self.assertEqual(flow["next"], "/chat")

    def test_flow_cookie_rejects_tampering_and_other_purpose(self) -> None:
        token = sso.encode_flow("st-1", "v-1", "n-1", "/")
        with self.assertRaises(sso.SsoError):
            sso.decode_flow(token + "x")
        wrong_purpose = jwt.encode(
            {"purpose": "access", "state": "st-1", "exp": int(time.time()) + 60},
            get_settings().jwt_secret,
            algorithm="HS256",
        )
        with self.assertRaises(sso.SsoError) as ctx:
            sso.decode_flow(wrong_purpose)
        self.assertEqual(ctx.exception.code, "flow_invalid")

    def test_flow_cookie_rejects_expired_flow(self) -> None:
        expired = jwt.encode(
            {"purpose": sso.FLOW_PURPOSE, "state": "st", "exp": int(time.time()) - 10},
            get_settings().jwt_secret,
            algorithm="HS256",
        )
        with self.assertRaises(sso.SsoError) as ctx:
            sso.decode_flow(expired)
        self.assertEqual(ctx.exception.code, "flow_expired")

    # ── id_token 校验 ─────────────────────────────────────────────
    def _verify(self, token, *, nonce="n-1"):
        original = sso._jwks_client
        sso._jwks_client = lambda _uri: _FakeJwksClient(self.public_key)  # type: ignore[assignment]
        try:
            return sso.verify_id_token(
                discovery={"jwks_uri": f"{ISSUER}/protocol/openid-connect/certs"},
                id_token=token,
                issuer=ISSUER,
                client_id=CLIENT_ID,
                nonce=nonce,
            )
        finally:
            sso._jwks_client = original  # type: ignore[assignment]

    def test_verify_id_token_happy_path(self) -> None:
        claims = self._verify(self._sign())
        self.assertEqual(claims["preferred_username"], "test001")
        self.assertEqual(claims["name"], "张三")

    def test_verify_id_token_rejects_wrong_audience(self) -> None:
        with self.assertRaises(sso.SsoError) as ctx:
            self._verify(self._sign(aud="someone-else"))
        self.assertEqual(ctx.exception.code, "invalid_id_token")

    def test_verify_id_token_rejects_wrong_issuer(self) -> None:
        with self.assertRaises(sso.SsoError) as ctx:
            self._verify(self._sign(iss="http://evil.example/realms/x"))
        self.assertEqual(ctx.exception.code, "invalid_id_token")

    def test_verify_id_token_rejects_expired(self) -> None:
        with self.assertRaises(sso.SsoError) as ctx:
            self._verify(self._sign(exp_offset=-120))
        self.assertEqual(ctx.exception.code, "invalid_id_token")

    def test_verify_id_token_rejects_nonce_mismatch(self) -> None:
        with self.assertRaises(sso.SsoError) as ctx:
            self._verify(self._sign(nonce="other"), nonce="n-1")
        self.assertEqual(ctx.exception.code, "nonce_mismatch")

    def test_verify_id_token_rejects_tampered_signature(self) -> None:
        token = self._sign()
        header, payload, signature = token.split(".")
        with self.assertRaises(sso.SsoError) as ctx:
            self._verify(f"{header}.{payload}.{signature[:-4]}AAAA")
        self.assertEqual(ctx.exception.code, "invalid_id_token")


if __name__ == "__main__":
    unittest.main(verbosity=2)
