"""Shared ARQ Redis settings parser for sandbox build components.

Correctly handles password, db index, and SSL from REDIS_URL.
"""
from __future__ import annotations

from urllib.parse import urlparse

from arq.connections import RedisSettings

from app.core.config import get_settings


def get_arq_redis_settings() -> RedisSettings:
    """Parse REDIS_URL into arq RedisSettings, preserving password/db/ssl."""
    parsed = urlparse(get_settings().redis_url)
    password = parsed.password or None
    database = 0
    if parsed.path and parsed.path not in ("", "/"):
        try:
            database = int(parsed.path.lstrip("/"))
        except ValueError:
            pass
    ssl = parsed.scheme in ("rediss", "redis+ssl")
    return RedisSettings(
        host=parsed.hostname or "127.0.0.1",
        port=parsed.port or 6379,
        password=password,
        database=database,
        ssl=ssl,
    )
