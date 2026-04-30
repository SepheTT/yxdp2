from __future__ import annotations

import base64
import os
import secrets
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from app.core.config import Settings, get_settings

SETTINGS_ENCRYPTION_ENV_VAR = "SETTINGS_ENCRYPTION_KEY"
_TEMP_KEY = secrets.token_bytes(32)
_TEMP_KID = f"temp_{os.getpid()}_{int(time.time())}"


class EncryptionKeyMalformed(RuntimeError):
    pass


class EncryptionKeyMissing(RuntimeError):
    pass


class EncryptionKeyMismatch(RuntimeError):
    pass


def validate_encryption_key(value: str) -> bytes:
    raw = str(value or "").strip()
    if not raw:
        raise EncryptionKeyMissing(f"{SETTINGS_ENCRYPTION_ENV_VAR} is required")
    try:
        key = base64.b64decode(raw, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise EncryptionKeyMalformed(f"{SETTINGS_ENCRYPTION_ENV_VAR} must be base64") from exc
    if len(key) != 32:
        raise EncryptionKeyMalformed(f"{SETTINGS_ENCRYPTION_ENV_VAR} must decode to 32 bytes")
    return key


@dataclass(frozen=True)
class KeyStatus:
    key_mode: str
    key_present: bool
    temporary_key_data_volatile: bool
    current_kid: str


class KeyManager:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        raw = os.getenv(SETTINGS_ENCRYPTION_ENV_VAR, "").strip()
        if raw:
            self._key = validate_encryption_key(raw)
            self.current_kid = "v1"
            self.key_mode = "persistent_v1"
            self.temporary_key_data_volatile = False
        elif self.settings.llm_mock_mode:
            self._key = _TEMP_KEY
            self.current_kid = _TEMP_KID
            self.key_mode = "temporary_mock"
            self.temporary_key_data_volatile = True
        else:
            raise EncryptionKeyMissing(f"{SETTINGS_ENCRYPTION_ENV_VAR} is required")

    @property
    def status(self) -> KeyStatus:
        return KeyStatus(
            key_mode=self.key_mode,
            key_present=bool(os.getenv(SETTINGS_ENCRYPTION_ENV_VAR, "").strip()),
            temporary_key_data_volatile=self.temporary_key_data_volatile,
            current_kid=self.current_kid,
        )

    def round_trip_ok(self) -> bool:
        sample = b"settings-encryption-round-trip"
        return self.decrypt(self.encrypt(sample.decode("utf-8"))).encode("utf-8") == sample

    def encrypt(self, plaintext: str) -> str:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        iv = secrets.token_bytes(12)
        ciphertext = AESGCM(self._key).encrypt(iv, str(plaintext or "").encode("utf-8"), None)
        return ":".join(
            (
                self.current_kid,
                base64.b64encode(iv).decode("ascii"),
                base64.b64encode(ciphertext).decode("ascii"),
            )
        )

    def decrypt(self, value: str) -> str:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        parts = str(value or "").split(":", 2)
        if len(parts) != 3:
            raise EncryptionKeyMalformed("ciphertext must be kid:iv:ciphertext")
        kid, iv_b64, ciphertext_b64 = parts
        if kid != self.current_kid:
            raise EncryptionKeyMismatch(f"ciphertext kid {kid!r} cannot be decrypted by active kid")
        iv = base64.b64decode(iv_b64)
        ciphertext = base64.b64decode(ciphertext_b64)
        return AESGCM(self._key).decrypt(iv, ciphertext, None).decode("utf-8")


@lru_cache(maxsize=1)
def get_key_manager() -> KeyManager:
    return KeyManager(get_settings())


def key_status_payload() -> dict[str, Any]:
    status = get_key_manager().status
    return {
        "settings_encryption_key_present": status.key_present,
        "key_mode": status.key_mode,
        "temporary_key_data_volatile": status.temporary_key_data_volatile,
    }


def reset_key_manager_cache() -> None:
    get_key_manager.cache_clear()
