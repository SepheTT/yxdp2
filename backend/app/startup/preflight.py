from __future__ import annotations

import logging
import sys

from app.core.config import Settings
from app.llm.key_manager import (
    EncryptionKeyMalformed,
    EncryptionKeyMissing,
    get_key_manager,
)

logger = logging.getLogger(__name__)
EX_CONFIG = 78


def preflight_check_env_and_keys(settings: Settings) -> None:
    """Stage 1 startup check: env/key only, no DB access."""
    try:
        manager = get_key_manager()
        manager.round_trip_ok()
    except (EncryptionKeyMissing, EncryptionKeyMalformed) as exc:
        if settings.llm_mock_mode:
            logger.warning("startup preflight using temporary mock settings key: %s", exc)
            return
        logger.critical(
            "startup_failed",
            extra={"event": "startup_failed", "code": "settings_encryption_key_invalid", "stage": "stage1"},
        )
        sys.exit(EX_CONFIG)
    except Exception as exc:  # noqa: BLE001
        logger.critical(
            "startup_failed",
            extra={"event": "startup_failed", "code": type(exc).__name__, "stage": "stage1"},
        )
        if settings.llm_mock_mode:
            logger.warning("settings key preflight degraded in mock mode: %s", exc)
            return
        sys.exit(EX_CONFIG)

    if settings.settings_encryption_key_present:
        logger.info("settings encryption key validated")
    else:
        logger.warning("temporary settings encryption key active; provider secrets written in this process are volatile")
