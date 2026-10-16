from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path

from app.core.config import get_settings
from app.core.database import execute, fetch_one, utc_now_iso

logger = logging.getLogger(__name__)

logger = logging.getLogger(__name__)


INITIAL_ADMIN_PASSWORD_FILE = Path("bootstrap") / "initial-admin-password.txt"


def _write_owner_only(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


def _seed_initial_admin(conn, settings) -> None:
    """Create the first admin; a generated password goes to an owner-only file, never to logs."""
    import secrets as _secrets
    from app.services.auth_service import create_user

    password = settings.initial_admin_password
    password_file = None
    if not password:
        password = _secrets.token_urlsafe(16)
        password_file = Path(settings.storage_root) / INITIAL_ADMIN_PASSWORD_FILE
        try:
            _write_owner_only(password_file, password + "\n")
        except OSError as exc:
            # Without a readable copy the generated password would lock everyone out.
            logger.error(
                "Initial admin not created: could not save the generated password to %s (%s). "
                "Set INITIAL_ADMIN_PASSWORD and restart.",
                password_file,
                exc.__class__.__name__,
            )
            return
    # Use "admin" as user_id to match hardcoded checks in skill_eval.py
    # (_check_owner_or_admin uses user_id == "admin") and skills.py
    # (updated_by = "admin" on import). PR2 will replace these with role checks.
    create_user(
        conn,
        user_id="admin",
        username=settings.initial_admin_username,
        password=password,
        role="admin",
        display_name="系统管理员",
    )
    if password_file is not None:
        logger.warning(
            "Admin user '%s' created with a generated password saved to %s (owner-only). "
            "Log in, change the password, then delete that file. "
            "Set INITIAL_ADMIN_PASSWORD to choose it yourself.",
            settings.initial_admin_username,
            password_file,
        )
    else:
        logger.warning(
            "Admin user '%s' created. Change password immediately!",
            settings.initial_admin_username,
        )


def ensure_seed_data(conn, *, ensure_retrieval_schema: bool = True) -> None:
    """Initialize the administrator and gateway identity; never install skills."""
    now = utc_now_iso()
    user_count = fetch_one(conn, "SELECT COUNT(*) AS cnt FROM users", ())
    if user_count and user_count["cnt"] == 0:
        _seed_initial_admin(conn, get_settings())

    # ── Nanobot gateway identity binding ──
    # UPSERT: insert or fix stale/inactive record. Role = 'member' (was 'reviewer').
    execute(
        conn,
        """
        INSERT INTO im_user_bindings(
            binding_id, im_platform, im_user_id, platform_user_id,
            role, display_name, is_active, created_at, updated_at
        ) VALUES (%s, 'nanobot', 'gateway', 'nanobot-gateway',
                  'member', 'Nanobot Gateway', true, %s, %s)
        ON CONFLICT (im_platform, im_user_id) DO UPDATE SET
            role = 'member',
            is_active = true,
            platform_user_id = EXCLUDED.platform_user_id,
            display_name = EXCLUDED.display_name,
            updated_at = EXCLUDED.updated_at
        """,
        (str(uuid.uuid4()), now, now),
    )
