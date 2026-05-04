"""Auth service: password hashing, JWT, user CRUD, API token management."""
from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import bcrypt
import jwt

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso

logger = logging.getLogger(__name__)

VALID_ACCESS_PROFILES = frozenset({"standard", "chat_first"})

# ── Password helpers ───────────────────────────────────────────────


_BCRYPT_MAX_BYTES = 72


def hash_password(plain: str) -> str:
    encoded = plain.encode()
    if len(encoded) > _BCRYPT_MAX_BYTES:
        # Pre-hash with SHA-256 to avoid bcrypt's 72-byte truncation
        encoded = hashlib.sha256(encoded).hexdigest().encode()
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    encoded = plain.encode()
    if len(encoded) > _BCRYPT_MAX_BYTES:
        encoded = hashlib.sha256(encoded).hexdigest().encode()
    return bcrypt.checkpw(encoded, hashed.encode())


# ── JWT helpers ────────────────────────────────────────────────────


def create_jwt(user_id: str, role: str, display_name: str) -> str:
    settings = get_settings()
    if not settings.jwt_secret:
        raise RuntimeError("JWT_SECRET is not configured")
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "role": role,
        "display_name": display_name,
        "iat": now,
        "exp": now + timedelta(hours=settings.jwt_expire_hours),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_jwt(token: str) -> Optional[dict]:
    """Decode JWT. Returns payload dict or None if expired/invalid."""
    settings = get_settings()
    if not settings.jwt_secret:
        return None
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None


def normalize_access_profile(
    role: Optional[str],
    access_profile: Optional[str],
    *,
    emit_warning: bool = True,
) -> str:
    """Clamp access_profile to the Phase 1 effective value returned to clients."""
    # TODO(chat-only-phase2): revisit the admin clamp before allowing any
    # non-standard admin access_profile combinations in later phases.
    if role == "admin":
        if emit_warning and access_profile not in {None, "standard"}:
            logger.warning(
                "Normalizing non-standard access_profile for admin user: %r -> 'standard'",
                access_profile,
            )
        return "standard"
    if access_profile in VALID_ACCESS_PROFILES:
        return access_profile
    if emit_warning and access_profile is not None:
        logger.warning(
            "Unknown access_profile %r for role %r; falling back to 'standard'",
            access_profile,
            role,
        )
    return "standard"


# ── User lookup ────────────────────────────────────────────────────


def get_user_by_id(conn: Any, user_id: str) -> Optional[dict]:
    return fetch_one(
        conn,
        "SELECT user_id, username, display_name, email, password_hash, "
        "role, access_profile, department, is_department_head, is_clinical_reviewer, "
        "is_active, created_at, updated_at "
        "FROM users WHERE user_id = %s",
        (user_id,),
    )


def get_user_by_username(conn: Any, username: str) -> Optional[dict]:
    return fetch_one(
        conn,
        "SELECT user_id, username, display_name, email, password_hash, "
        "role, access_profile, department, is_department_head, is_clinical_reviewer, "
        "is_active, created_at, updated_at "
        "FROM users WHERE username = %s",
        (username,),
    )


# ── Login ──────────────────────────────────────────────────────────


def authenticate_user(conn: Any, username: str, password: str) -> dict:
    """Authenticate user by username + password. Returns user row or raises ValueError."""
    user = get_user_by_username(conn, username)
    if not user:
        raise ValueError("invalid username or password")
    if not user["is_active"]:
        raise ValueError("account is disabled")
    if not verify_password(password, user["password_hash"]):
        raise ValueError("invalid username or password")
    return user


# ── User CRUD ──────────────────────────────────────────────────────


def create_user(
    conn: Any,
    *,
    username: str,
    password: str,
    role: str = "member",
    access_profile: str = "standard",
    display_name: Optional[str] = None,
    email: Optional[str] = None,
    user_id: Optional[str] = None,
) -> str:
    """Create a new user. Returns user_id."""
    user_id = user_id or str(uuid.uuid4())
    now = utc_now_iso()
    execute(
        conn,
        """INSERT INTO users(user_id, username, display_name, email,
           password_hash, role, access_profile, is_active, created_at, updated_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, true, %s, %s)""",
        (
            user_id,
            username,
            display_name or username,
            email,
            hash_password(password),
            role,
            access_profile,
            now,
            now,
        ),
    )
    return user_id


def update_user_password(conn: Any, user_id: str, new_password: str) -> None:
    now = utc_now_iso()
    execute(
        conn,
        "UPDATE users SET password_hash = %s, updated_at = %s WHERE user_id = %s",
        (hash_password(new_password), now, user_id),
    )


def update_user_profile(
    conn: Any,
    user_id: str,
    *,
    display_name: Optional[str] = None,
    email: Optional[str] = None,
) -> dict:
    """Update user profile fields (only non-None values). Returns updated user."""
    updates: list[str] = []
    params: list[Any] = []
    if display_name is not None:
        updates.append("display_name = %s")
        params.append(display_name)
    if email is not None:
        updates.append("email = %s")
        params.append(email)
    if not updates:
        user = get_user_by_id(conn, user_id)
        if not user:
            raise ValueError("user not found")
        return user
    updates.append("updated_at = %s")
    params.append(utc_now_iso())
    params.append(user_id)
    execute(
        conn,
        f"UPDATE users SET {', '.join(updates)} WHERE user_id = %s",
        tuple(params),
    )
    user = get_user_by_id(conn, user_id)
    if not user:
        raise ValueError("user not found")
    return user


# ── API Token ──────────────────────────────────────────────────────


def create_api_token(conn: Any, user_id: str, name: str = "default") -> tuple[str, str]:
    """Create API token. Returns (token_id, plain_token). Hash stored in DB."""
    token_id = str(uuid.uuid4())
    plain_token = f"mao_{secrets.token_urlsafe(32)}"
    token_prefix = plain_token[:8]
    token_hash = hashlib.sha256(plain_token.encode()).hexdigest()
    now = utc_now_iso()
    execute(
        conn,
        """INSERT INTO user_api_tokens(token_id, user_id, token_prefix,
           token_hash, name, created_at)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (token_id, user_id, token_prefix, token_hash, name, now),
    )
    return token_id, plain_token


def lookup_api_key(conn: Any, token: str) -> Optional[str]:
    """SHA-256 hash the token, look up user_api_tokens. Returns user_id or None."""
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    row = fetch_one(
        conn,
        "SELECT token_id, user_id FROM user_api_tokens "
        "WHERE token_hash = %s AND revoked_at IS NULL",
        (token_hash,),
    )
    if not row:
        return None
    # Update last_used_at
    execute(
        conn,
        "UPDATE user_api_tokens SET last_used_at = %s WHERE token_id = %s",
        (utc_now_iso(), row["token_id"]),
    )
    return row["user_id"]


def list_api_tokens(conn: Any, user_id: str) -> list[dict]:
    rows = fetch_all(
        conn,
        "SELECT token_id, name, token_prefix, created_at, last_used_at, revoked_at "
        "FROM user_api_tokens WHERE user_id = %s ORDER BY created_at DESC",
        (user_id,),
    )
    return [
        {
            "token_id": r["token_id"],
            "name": r["name"],
            "token_prefix": r["token_prefix"],
            "created_at": r["created_at"],
            "last_used_at": r["last_used_at"],
            "revoked": r["revoked_at"] is not None,
        }
        for r in rows
    ]


def revoke_api_token(conn: Any, user_id: str, token_id: str) -> bool:
    """Revoke a token. Returns True if found and revoked."""
    row = fetch_one(
        conn,
        "SELECT token_id FROM user_api_tokens WHERE token_id = %s AND user_id = %s",
        (token_id, user_id),
    )
    if not row:
        return False
    execute(
        conn,
        "UPDATE user_api_tokens SET revoked_at = %s WHERE token_id = %s",
        (utc_now_iso(), token_id),
    )
    return True
