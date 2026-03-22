"""Shared ARQ Redis settings parser for sandbox build components.

Handles password, username, db index, SSL, and query-string overrides
from REDIS_URL. Lazy-imports arq to avoid hard dependency at import time.
"""
from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from app.core.config import get_settings


def get_arq_redis_settings():
    """Parse REDIS_URL into arq RedisSettings.

    Supports:
      redis://host:port/db
      redis://user:pass@host:port/db
      rediss://... (TLS)
      redis://host:port?db=1
      unix:///path/to/socket?db=0
    """
    from arq.connections import RedisSettings  # lazy import — avoid hard dep

    url = get_settings().redis_url
    parsed = urlparse(url)

    # Unix socket
    if parsed.scheme == "unix" or (not parsed.hostname and parsed.path and "/" in parsed.path):
        qs = parse_qs(parsed.query)
        db = int(qs.get("db", ["0"])[0])
        return RedisSettings(unix_socket_path=parsed.path, database=db)

    password = parsed.password or None
    username = parsed.username or None

    # DB from path (/0, /1, ...) or query string (?db=1)
    database = 0
    if parsed.path and parsed.path not in ("", "/"):
        try:
            database = int(parsed.path.lstrip("/"))
        except ValueError:
            pass
    qs = parse_qs(parsed.query)
    if "db" in qs:
        try:
            database = int(qs["db"][0])
        except ValueError:
            pass

    ssl = parsed.scheme in ("rediss", "redis+ssl")

    kwargs = dict(
        host=parsed.hostname or "127.0.0.1",
        port=parsed.port or 6379,
        password=password,
        database=database,
        ssl=ssl,
    )
    # ARQ RedisSettings supports conn_kwargs for extra params like username
    if username:
        kwargs["conn_kwargs"] = {"username": username}

    return RedisSettings(**kwargs)
